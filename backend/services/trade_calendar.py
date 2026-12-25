"""本地交易日历读取（数据来自 trade_calendar 表；每日任务里的 refresh_if_short 自动补下一年）。

进程内缓存一份 set，避免每次判断交易日都查库；trade_calendar 数据极少变动
（交易所日历一旦公布基本不回溯修改），缓存过期风险可忽略。

2026-12-25:表只到 2026-12-31,以前过了最后一天会把每一天都当休市(待成交单不执行、下个交易日算到 30 天后)。
现在:问到表覆盖不到的日期,先重读一次库(最多 10 分钟一次),还没有就按周一到周五判断并记一条警告。
"""
from __future__ import annotations

import logging
import sqlite3
import threading
import time
from datetime import date, timedelta

import config

logger = logging.getLogger(__name__)
REFRESH_WITHIN_DAYS = 60  # 日历离用完不到这么多天就去取下一年
_RELOAD_SECS = 600
_lock = threading.Lock()
_open_dates: set[str] | None = None
_reloaded_at = 0.0


def _load() -> set[str]:
    global _open_dates
    with _lock:
        if _open_dates is None:
            try:
                conn = sqlite3.connect(config.DB_PATH)
            except sqlite3.OperationalError:  # 库打不开(CI 没有 data/):退化,不缓存
                return set()
            try:
                rows = conn.execute(
                    "SELECT cal_date FROM trade_calendar WHERE is_open=1"
                ).fetchall()
            except sqlite3.OperationalError:  # 没有日历表(新库 / 测试库):退化为工作日,不缓存
                return set()
            finally:
                conn.close()
            _open_dates = {r[0] for r in rows}
        return _open_dates


def is_trading_day(d: date) -> bool:
    """本地交易日历是否为交易日；表为空（未同步过）时退化为周一到周五的近似判断。"""
    open_dates = _load()
    if not open_dates:
        return d.weekday() < 5
    iso = d.isoformat()
    if iso in open_dates:
        return True
    if iso <= _covers_to(open_dates):
        return False
    open_dates = _reload()  # 日历覆盖不到这天:可能每日任务刚补了下一年
    if open_dates and iso <= _covers_to(open_dates):
        return iso in open_dates
    return d.weekday() < 5


def _covers_to(open_dates: set[str]) -> str:
    """日历覆盖到哪天。交易所按整年公布,所以是最后一个交易日那一年的年底。"""
    return f"{max(open_dates)[:4]}-12-31"


def _reload() -> set[str]:
    """重读一次日历(最多每 _RELOAD_SECS 秒一次);读不到就保留原来的。"""
    global _open_dates, _reloaded_at
    now = time.monotonic()
    old = _open_dates or set()
    if _reloaded_at and now - _reloaded_at < _RELOAD_SECS:
        return old
    _reloaded_at = now
    _open_dates = None
    new = _load()
    if not new or (old and max(new) <= max(old)):
        _open_dates = old
        logger.warning("交易日历只到 %s,之后按周一到周五判断(不认节假日)", _covers_to(old) if old else "空")
        return old
    return new


def next_trading_day(d: date, max_days: int = 30) -> date:
    """d 之后（不含 d）的下一个交易日；表为空时退化为下一个工作日。"""
    cur = d
    for _ in range(max_days):
        cur = cur + timedelta(days=1)
        if is_trading_day(cur):
            return cur
    return cur


def trading_days_back(end: str, n: int, conn: sqlite3.Connection | None = None) -> list[str]:
    """截至 end('YYYY-MM-DD',是交易日则含)最近 n 个交易日,升序。

    D7 第 3 批 ⑥:以前好几处拿"行情表里出现过的日期"当交易日历,行情缺一天 / 当天只写进几行时
    "n 个交易日前"就算错。日历表为空或覆盖不到时按行情表里的日期(以前的做法),两样都没有才按工作日。"""
    open_dates = _load()
    end = str(end)[:10]
    if open_dates and end > _covers_to(open_dates):
        open_dates = _reload()
    if open_dates and end <= _covers_to(open_dates):  # 超出日历末尾时走下面,按行情表里的日期数
        days = sorted(x for x in open_dates if x <= end)
        if len(days) >= n and min(open_dates) <= days[-n]:
            return days[-n:]
    # 日历表为空,或覆盖不到这么早(主机 / 开发机的表从 2024 年起):退回按行情表里出现过的日期数(以前的做法)。
    # 调用方给了连接就用它(和调用方读同一个库),否则开 config.DB_PATH
    own = conn is None
    rows = []
    try:
        c = conn if conn is not None else sqlite3.connect(config.DB_PATH)
        try:
            rows = c.execute(
                """SELECT DISTINCT trade_date FROM stock_daily_quotes
                   WHERE trade_date <= ? AND close IS NOT NULL ORDER BY trade_date DESC LIMIT ?""",
                (end, n),
            ).fetchall()
        finally:
            if own:
                c.close()
    except sqlite3.OperationalError:
        rows = []
    if rows:
        return sorted(r[0] for r in rows)
    d = date.fromisoformat(end)
    out: list[str] = []
    for _ in range(n * 3 + 30):
        if d.weekday() < 5:
            out.append(d.isoformat())
            if len(out) >= n:
                break
        d -= timedelta(days=1)
    return sorted(out)


def prev_trading_day(end: str, conn: sqlite3.Connection | None = None) -> str:
    """end('YYYY-MM-DD')之前(不含)最近一个交易日。"""
    d = date.fromisoformat(str(end)[:10]) - timedelta(days=1)
    return trading_days_back(d.isoformat(), 1, conn)[0]


def invalidate_cache() -> None:
    """交易日历重新同步后调用，清空进程内缓存。"""
    global _open_dates
    with _lock:
        _open_dates = None


def refresh_if_short(conn: sqlite3.Connection, today: date, fetch=None, within: int = REFRESH_WITHIN_DAYS) -> str:
    """日历离用完不到 within 天就去 Tushare 取到明年底,只增不改历史。交易所一般 11–12 月公布下一年,没公布就明天再试。"""
    last = conn.execute("SELECT MAX(cal_date) FROM trade_calendar").fetchone()[0]
    if last and last >= (today + timedelta(days=within)).isoformat():
        return ""
    if fetch is None:
        from services.tushare_adapter import fetch_trade_calendar as fetch
    start = date.fromisoformat(last) + timedelta(days=1) if last else date(today.year - 2, 1, 1)
    rows = fetch(start.strftime("%Y%m%d"), f"{today.year + 1}1231")
    if not rows:
        return f"交易日历只到 {last},交易所还没公布下一年"
    conn.executemany(
        "INSERT INTO trade_calendar (cal_date, is_open) VALUES (?,?) ON CONFLICT(cal_date) DO UPDATE SET is_open=excluded.is_open", rows)
    conn.commit()
    invalidate_cache()
    return f"交易日历补到 {max(r[0] for r in rows)}"
