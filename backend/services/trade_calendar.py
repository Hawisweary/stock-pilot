"""本地交易日历读取（数据来自 trade_calendar 表，由 scripts/tushare_sync_trade_calendar.py 同步）。

进程内缓存一份 set，避免每次判断交易日都查库；trade_calendar 数据极少变动
（交易所日历一旦公布基本不回溯修改），缓存过期风险可忽略。
"""
from __future__ import annotations

import sqlite3
import threading
from datetime import date, timedelta

import config

_lock = threading.Lock()
_open_dates: set[str] | None = None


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
    return d.isoformat() in open_dates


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
    if open_dates:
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
