"""线上评分 / 交易信号取日线:SQLite 还是 ArcticDB(D7 读取方迁移第 3 批第 ②③ 组)。

开关 `AFR_LIVE_ENGINE=arctic`(默认 sqlite,不设就和以前完全一样)。和研究层 / 因子 / K 线的开关分开,可单独回退。

打开后,下面这些模块"按股票取最近 N 根 K 线"改从这里取(返回的列和顺序同原来的 SQL):
- 交易信号:动量选股、海龟入场打分、海龟出场序列、动量崩溃卖出
- 评分:风险分、情绪分、波动 / 流动性预测、V5 Beta、V5 情绪代理(换手分位)
- 全市场聚合(市场状态特征、行业轮动):install_shadow 在它们的连接上建同名临时表,原 SQL 不改

数据:ArcticDB 最近 LOOKBACK_DAYS 个自然日,**前复权(以窗口内最新复权因子为基准 = 当前原始价口径)**,
成交量按股、成交额按元、换手率取 daily_basic;ArcticDB 还没写进去的最近几天用 SQLite 的行补上(原始价,
复权因子视同不变)。前复权以最新因子为基准,所以和海龟已存止损价(按除权换算到当前口径,
portfolio_svc._turtle_stop_on)可以直接比较。进程内缓存 CACHE_SECS 秒。
为什么要换:SQLite 的开高低收在除权后会被改写成前复权、和原始价混在一起;成交量手 / 股混用
(12/6 对比:动量选股前 10 只两边一只不重合,原因就是成交量单位)。
"""
from __future__ import annotations

import logging
import os
import threading
import time
from datetime import date, timedelta
from typing import Iterable, Optional

import numpy as np

LOOKBACK_DAYS = 400
EXRIGHTS_TOL = 0.005  # 补数那天交易所昨收和序列里前一天收盘差超过 0.5% → 当天除权

logger = logging.getLogger(__name__)
CACHE_SECS = 600
COLS = ("open", "high", "low", "close", "volume", "amount", "turnover")

_lock = threading.Lock()
_cache: dict = {"key": None, "at": 0.0, "data": None}


def use_live_arctic() -> bool:
    return os.getenv("AFR_LIVE_ENGINE", "sqlite").strip().lower() == "arctic"


def _load(db_path: str, lib=None) -> dict:
    """→ {stock_id: (dates[str], ndarray(n, len(COLS)))},日期升序。"""
    import pandas as pd

    from services import arctic_store as st

    lib = lib or st.get_library(st.LIB_CN, create=False)
    last = st.last_date(st.DAILY, lib)
    from db_util import connect_db

    conn = connect_db(ro=True, path=db_path)
    try:
        ids = {str(r[1]): int(r[0]) for r in conn.execute("SELECT id, code FROM stocks").fetchall() if r[1]}
        out: dict = {}
        if last is not None:
            start = (last - pd.Timedelta(days=LOOKBACK_DAYS)).strftime("%Y-%m-%d")
            q = st.read_daily(start, None, columns=["open", "high", "low", "close", "volume", "amount"],
                              adjust="qfq", lib=lib)
            tr = st.read_panel(st.BASIC, start, None, columns=["turnover_rate"], lib=lib)
            df = q.join(tr, how="left").reset_index()
            df = df[df["close"].notna()]
            df["sid"] = df["ts_code"].str[:6].map(ids)
            df = df[df["sid"].notna()].sort_values(["sid", "trade_date"])
            df["d"] = df["trade_date"].dt.strftime("%Y-%m-%d")
            vals = df[["open", "high", "low", "close", "volume", "amount", "turnover_rate"]].to_numpy(dtype="float64")
            sids = df["sid"].astype(int).to_numpy()
            dates = df["d"].to_numpy()
            cut = np.flatnonzero(np.diff(sids)) + 1
            for a, b in zip(np.r_[0, cut], np.r_[cut, len(sids)]):
                out[int(sids[a])] = (list(dates[a:b]), vals[a:b])
        # ArcticDB 还没写进去的最近几天:SQLite 原始价补上
        since = last.strftime("%Y-%m-%d") if last is not None else (date.today() - timedelta(days=LOOKBACK_DAYS)).isoformat()
        have = {r[1] for r in conn.execute("PRAGMA table_info(stock_daily_quotes)")}
        cols = [c if c in have else "NULL" for c in ("open", "high", "low", "close", "volume", "amount", "turnover")]
        chg_col = "change_pct" if "change_pct" in have else "NULL"
        fill = conn.execute(
            f"""SELECT stock_id, trade_date, {','.join(cols)}, {chg_col} FROM stock_daily_quotes
                WHERE trade_date > ? AND close IS NOT NULL ORDER BY stock_id, trade_date""", (since,)).fetchall()
        rebased: list[str] = []
        for r in fill:
            sid = int(r[0])
            row = np.array([np.nan if v is None else float(v) for v in r[2:-1]], dtype="float64")
            if sid in out:
                ds, v = out[sid]
                # 补的是原始价,接在前复权序列后面。补的那天如果除权(交易所昨收 ≠ 序列前一天收盘),
                # 把前面的价格按 昨收 / 前收 整体换算到当天口径(= 以当天为基准重新前复权),否则会出现假跌
                ratio = _exrights_ratio(row[3], r[-1], v[-1, 3])
                if ratio is not None:
                    v = v.copy()
                    v[:, :4] *= ratio
                    rebased.append(f"{sid}@{r[1]}×{ratio:.4f}")
                out[sid] = (ds + [str(r[1])], np.vstack([v, row]))
            else:
                out[sid] = ([str(r[1])], row.reshape(1, -1))
        if rebased:
            logger.warning("[live_quotes] ArcticDB 之后补的 SQLite 行情当天有除权,前面价格已换算: %s",
                           ", ".join(rebased[:20]) + (f" 等 {len(rebased)} 只" if len(rebased) > 20 else ""))
        return out
    finally:
        conn.close()


def _exrights_ratio(close, change_pct, prev_close) -> Optional[float]:
    """补数那天的交易所昨收(close / (1 + 涨跌幅))和序列前一天收盘差超过 EXRIGHTS_TOL → 换算系数,否则 None。"""
    try:
        close, change_pct, prev_close = float(close), float(change_pct), float(prev_close)
    except (TypeError, ValueError):
        return None
    if not (close > 0 and prev_close > 0) or change_pct <= -100 or np.isnan(change_pct):
        return None
    ref = close / (1 + change_pct / 100)
    ratio = ref / prev_close
    return ratio if abs(ratio - 1) > EXRIGHTS_TOL else None


def panel(db_path: Optional[str] = None, lib=None) -> dict:
    import config

    path = db_path or config.DB_PATH
    with _lock:
        key = (path, id(lib) if lib is not None else None)
        if _cache["key"] == key and _cache["data"] is not None and time.time() - _cache["at"] < CACHE_SECS:
            return _cache["data"]
        data = _load(path, lib)
        _cache.update(key=key, at=time.time(), data=data)
        return data


def clear_cache() -> None:
    with _lock:
        _cache.update(key=None, at=0.0, data=None)


def rows(stock_id: int, n: int, cols: Iterable[str] = ("trade_date", "close"), *, before: Optional[str] = None,
         as_dict: bool = False, db_path: Optional[str] = None, lib=None) -> list:
    """等同 `SELECT cols FROM stock_daily_quotes WHERE stock_id=? AND close IS NOT NULL [AND trade_date <= before]
    ORDER BY trade_date DESC LIMIT n`:新的在前。cols 可含 trade_date 和 COLS 里的列。"""
    hit = panel(db_path, lib).get(int(stock_id))
    if not hit:
        return []
    dates, vals = hit
    end = len(dates)
    if before:
        import bisect

        end = bisect.bisect_right(dates, str(before)[:10])
    lo = max(0, end - int(n))
    cols = list(cols)
    idx = [COLS.index(c) if c != "trade_date" else -1 for c in cols]
    out = []
    for i in range(end - 1, lo - 1, -1):
        rec = []
        for c, j in zip(cols, idx):
            if j < 0:
                rec.append(dates[i])
            else:
                v = vals[i, j]
                rec.append(None if v != v else float(v))
        out.append(dict(zip(cols, rec)) if as_dict else tuple(rec))
    return out


def stock_ids(db_path: Optional[str] = None, lib=None) -> list[int]:
    return sorted(panel(db_path, lib))


def install_shadow(conn, days: int = 120, db_path: Optional[str] = None, lib=None) -> bool:
    """开关打开时,在 conn 上建同名临时表 temp.stock_daily_quotes(最近 days 个自然日,数据同 rows()):
    SQLite 不带库名的表名先找 temp,所以调用方原来的 SQL 一字不改就读到 ArcticDB 的前复权行情。
    给"全市场某天"一类的聚合查询用(市场状态、行业轮动)。连接关闭时临时表自动消失;要提前去掉用 drop_shadow。
    返回是否装上。只读用途:不要往这个连接上的 stock_daily_quotes 写。"""
    if not use_live_arctic():
        return False
    import config

    data = panel(db_path or config.DB_PATH, lib)
    cutoff = (date.today() - timedelta(days=days)).isoformat()
    conn.execute("DROP TABLE IF EXISTS temp.stock_daily_quotes")
    conn.execute("""CREATE TEMP TABLE stock_daily_quotes (stock_id INTEGER, trade_date TEXT, open REAL, high REAL,
                    low REAL, close REAL, volume REAL, amount REAL, turnover REAL, adj_close REAL,
                    change_pct REAL, is_suspended INTEGER DEFAULT 0)""")
    batch = []
    for sid, (dates, vals) in data.items():
        for i, d in enumerate(dates):
            if d < cutoff:
                continue
            v = [None if x != x else float(x) for x in vals[i]]
            batch.append((sid, d, v[0], v[1], v[2], v[3], v[4], v[5], v[6], v[3]))
    conn.executemany("""INSERT INTO temp.stock_daily_quotes (stock_id, trade_date, open, high, low, close, volume,
                        amount, turnover, adj_close) VALUES (?,?,?,?,?,?,?,?,?,?)""", batch)
    conn.execute("CREATE INDEX temp.sdq_sd ON stock_daily_quotes(stock_id, trade_date)")
    conn.execute("CREATE INDEX temp.sdq_d ON stock_daily_quotes(trade_date)")
    return True


def drop_shadow(conn) -> None:
    conn.execute("DROP TABLE IF EXISTS temp.stock_daily_quotes")
