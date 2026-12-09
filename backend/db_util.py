"""统一 SQLite 连接工厂 — SEC-OPS P1-4 / D8(2026-12-06)

规则：
- 新代码禁止裸 sqlite3.connect(DB_PATH)，统一用 connect_db() / write_tx()
  (tests/test_db_connect_ratchet.py 卡住 services / api 里裸连接的数量,只能减不能增)
- 所有连接:WAL + busy_timeout 30 秒(等锁而不是立刻报 database is locked)
- write=True:写事务一开始就拿写锁(isolation_level=IMMEDIATE,Python 在第一条写语句前自动 BEGIN IMMEDIATE),
  拿不到按 busy_timeout 排队;不会出现"先读后写、读锁升写锁时直接报 locked、不理会 busy_timeout"
- ro=True:PRAGMA query_only=ON
- 写事务计时:从开始到 commit / rollback / close 超过 AFR_LONG_TX_SECS(默认 5 秒)记一行 warning
  (logger afr.db,带开始事务的文件:行号:函数)。D8 第 2 步:跑一段时间看还有哪些长事务,逐个改
- 写事务里不要调网络 / LLM;批量写每 N 行提交一次
- install_tx_timer()(config 导入时自动装,AFR_TX_TIMER=0 关):裸 sqlite3.connect 也换成 TimedConnection,
  只计时、不改事务开法;长写事务另写一份到 data/logs/db_long_tx.log。12/9 发现:每日 / 夜间 / 每周任务在子进程里跑,
  成功时调度器丢掉子进程的 stderr,原来那行 warning 看不到;400 多处裸连接也没计时 → 主机"长写事务 0 次"不能当基线
"""
from __future__ import annotations

import logging
import os
import sqlite3
import sys
import time
from contextlib import contextmanager
from typing import Iterator, Optional

from config import DB_PATH

logger = logging.getLogger("afr.db")
LONG_TX_SECS = float(os.getenv("AFR_LONG_TX_SECS", "5"))
BUSY_TIMEOUT_MS = 30000
_HERE = os.path.abspath(__file__)


def _origin() -> str:
    f = sys._getframe(2)
    while f is not None and os.path.abspath(f.f_code.co_filename) == _HERE:
        f = f.f_back
    if f is None:
        return "?"
    fn = f.f_code.co_filename
    short = fn.split("backend" + os.sep, 1)[-1]
    return f"{short}:{f.f_lineno}:{f.f_code.co_name}"


class TimedConnection(sqlite3.Connection):
    """记录写事务时长的连接。只在 execute / executemany 之后看 in_transaction,开销可忽略。"""

    _tx_start: Optional[float] = None
    _tx_origin: str = ""

    def _mark(self) -> None:
        if self._tx_start is None and self.in_transaction:
            self._tx_start = time.monotonic()
            self._tx_origin = _origin()

    def _finish(self, how: str) -> None:
        if self._tx_start is None:
            return
        secs = time.monotonic() - self._tx_start
        self._tx_start = None
        if secs >= LONG_TX_SECS:
            logger.warning("[D8] 长写事务 %.1fs(%s)起于 %s", secs, how, self._tx_origin)

    def _sync(self) -> None:
        """语句之后对一下状态:事务被 SQL 的 COMMIT / ROLLBACK 结束了就收尾,新开了就记起点。"""
        if self._tx_start is not None and not self.in_transaction:
            self._finish("语句结束")
        self._mark()

    def execute(self, *args, **kwargs):
        cur = super().execute(*args, **kwargs)
        self._sync()
        return cur

    def executemany(self, *args, **kwargs):
        cur = super().executemany(*args, **kwargs)
        self._sync()
        return cur

    def executescript(self, *args, **kwargs):  # 脚本前会先提交未完成的事务
        if self._tx_start is not None:
            self._finish("executescript")
        cur = super().executescript(*args, **kwargs)
        self._sync()
        return cur

    def __exit__(self, *exc):  # `with conn:` 在 C 层提交 / 回滚,不经过下面的 commit()
        r = super().__exit__(*exc)
        if self._tx_start is not None and not self.in_transaction:
            self._finish("with 块结束")
        return r

    def commit(self) -> None:
        super().commit()
        self._finish("commit")

    def rollback(self) -> None:
        super().rollback()
        self._finish("rollback")

    def close(self) -> None:
        if self.in_transaction:
            self._finish("未提交就关闭")
        super().close()


def connect_db(*, write: bool = False, ro: bool = False, path: Optional[str] = None) -> sqlite3.Connection:
    """返回已配置 WAL + busy_timeout 的 SQLite 连接(row_factory = sqlite3.Row)。

    Args:
        write: 写连接:写事务一开始就拿写锁(BEGIN IMMEDIATE)
        ro:    只读连接，设 PRAGMA query_only=ON
        path:  默认 config.DB_PATH(测试 / 影子库用)
    """
    import config

    conn = sqlite3.connect(path or config.DB_PATH or DB_PATH, timeout=BUSY_TIMEOUT_MS / 1000,
                           factory=TimedConnection, isolation_level="IMMEDIATE" if write else "")
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
    if ro:
        conn.execute("PRAGMA query_only=ON")
    conn.row_factory = sqlite3.Row
    return conn


@contextmanager
def write_tx(conn: Optional[sqlite3.Connection] = None) -> Iterator[sqlite3.Connection]:
    """短写事务:BEGIN IMMEDIATE → 执行 → commit,出错 rollback。不传 conn 时自己开、自己关。

        with write_tx() as c:
            c.execute("UPDATE ...")
    """
    own = conn is None
    c = conn or connect_db(write=True)
    try:
        if not c.in_transaction:
            c.execute("BEGIN IMMEDIATE")
        yield c
        c.commit()
    except BaseException:
        c.rollback()
        raise
    finally:
        if own:
            c.close()


# 原始 connect 存在 sqlite3 模块上:importlib.reload(db_util)(有测试这么做)后不会一层套一层
_REAL_CONNECT = getattr(sqlite3, "_afr_real_connect", sqlite3.connect)
sqlite3._afr_real_connect = _REAL_CONNECT
_installed = False


def install_tx_timer(log_dir: Optional[str] = None) -> bool:
    """裸 sqlite3.connect 默认用 TimedConnection(调用方自己给了 factory 就不动);长写事务写到 log_dir/db_long_tx.log。
    只计时,不改 isolation_level / 超时,行为不变。重复调用无副作用。返回这次是否新装。"""
    global _installed
    if _installed:
        return False

    def _connect(*args, **kwargs):
        if len(args) < 6 and "factory" not in kwargs:   # 第 6 个位置参数是 factory
            kwargs["factory"] = TimedConnection
        return _REAL_CONNECT(*args, **kwargs)

    sqlite3.connect = _connect
    if log_dir:
        try:
            os.makedirs(log_dir, exist_ok=True)
            path = os.path.abspath(os.path.join(log_dir, "db_long_tx.log"))
            if not any(getattr(x, "baseFilename", None) == path for x in logger.handlers):
                h = logging.FileHandler(path, encoding="utf-8", delay=True)
                h.setFormatter(logging.Formatter("%(asctime)s pid=%(process)d %(message)s"))
                h.setLevel(logging.WARNING)
                logger.addHandler(h)
        except OSError:
            pass
    _installed = True
    return True


def auto_install() -> bool:
    """config / db_util 导入时调用:AFR_TX_TIMER=0 不装;测试里只计时不写日志文件。"""
    if os.getenv("AFR_TX_TIMER", "1") == "0":
        return False
    import config

    testing = "pytest" in sys.modules or os.getenv("TESTING") == "1"
    return install_tx_timer(None if testing else os.path.join(config.DATA_DIR, "logs"))


try:
    auto_install()
except Exception:  # noqa: BLE001
    pass
