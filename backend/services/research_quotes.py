"""研究层(回测 / IC / 机器学习)日线取数 —— D7 读取方迁移第 1 批。

默认仍读 SQLite(各调用方原来的 SQL 一字不动);设环境变量 `AFR_RESEARCH_ENGINE=arctic` 时改从 ArcticDB 取,
返回和原来同样形状的数据,方便在主机上两种都跑、对比结果后再切换。

和 SQLite 路径的差别(切换前要知道):
- 价格统一是 Tushare 原始价按复权因子算的前复权价(以查询区间内每只股票最后一个因子为基准)。
  SQLite 的 close 里原始价和(腾讯源的)前复权价混着存,跨除权日算收益会错;adj_close 是腾讯口径的前复权
- 成交量单位统一为股(SQLite 有一段是手)
- 停牌日没有行(Tushare 不出停牌股的日线);SQLite 有些停牌日有行、is_suspended=1
- 股票池仍按调用方原来的口径(SQLite stocks 表),所以不会因为换数据源引入退市股;以后要去掉幸存者偏差另说
"""
from __future__ import annotations

import os
import sqlite3
from typing import Iterable, Optional

import pandas as pd

DAILY_COLS = ("open", "high", "low", "close", "pre_close", "change", "change_pct", "volume", "amount")
RATIO_COL = "adj_ratio"          # 复权价 / 原始价(只在 adjust 不为 None 时有意义)
BASIC_COLS = {"turnover": "turnover_rate"}  # 调用方列名 → daily_basic 列


def use_arctic() -> bool:
    return os.getenv("AFR_RESEARCH_ENGINE", "sqlite").strip().lower() == "arctic"


def stock_codes(active_only: bool = True, db_path: Optional[str] = None) -> dict[str, int]:
    """SQLite stocks 表:6 位代码 → stock_id(和原 SQL 里 JOIN stocks 的股票池一致)。"""
    from config import DB_PATH

    conn = sqlite3.connect(f"file:{db_path or DB_PATH}?mode=ro", uri=True, timeout=30)
    try:
        sql = "SELECT code, id FROM stocks" + (" WHERE is_active = 1" if active_only else "")
        return {str(c): int(i) for c, i in conn.execute(sql).fetchall() if c}
    finally:
        conn.close()


def arctic_quotes(start: Optional[str] = None, end: Optional[str] = None, columns: Iterable[str] = ("close",),
                  codes: Optional[Iterable[str]] = None, adjust: Optional[str] = "qfq", lib=None) -> pd.DataFrame:
    """ArcticDB 日线 → 列 code(6 位)、trade_date('YYYY-MM-DD')、columns,按 code、trade_date 排序。

    columns 可含 DAILY_COLS 和 'turnover'(daily_basic.turnover_rate,%);start / end 'YYYY-MM-DD' 或 None。
    codes 为 None 时取 SQLite stocks 表 is_active=1 的股票。
    """
    from services import arctic_store as st

    columns = list(columns)
    bad = [c for c in columns if c not in DAILY_COLS and c not in BASIC_COLS and c != RATIO_COL]
    if bad:
        raise ValueError(f"不支持的列 {bad}")
    lib = lib or st.get_library(st.LIB_CN, create=False)
    codes = list(stock_codes(True) if codes is None else codes)
    out_cols = ["code", "trade_date", *columns]
    if not codes:
        return pd.DataFrame(columns=out_cols)
    dcols = [c for c in columns if c in DAILY_COLS] or ["close"]
    df = st.read_daily(start, end, codes=codes, columns=dcols, adjust=adjust, lib=lib,
                       with_ratio=RATIO_COL in columns)
    bcols = [BASIC_COLS[c] for c in columns if c in BASIC_COLS]
    if bcols and not df.empty:
        b = st.read_panel(st.BASIC, start, end, codes=codes, columns=bcols, lib=lib)
        df = df.join(b.rename(columns={v: k for k, v in BASIC_COLS.items()}), how="left")
    if df.empty:
        return pd.DataFrame(columns=out_cols)
    df = df.reset_index()
    df["code"] = df["ts_code"].str[:6]
    df["trade_date"] = df["trade_date"].dt.strftime("%Y-%m-%d")
    return df[out_cols].sort_values(["code", "trade_date"], kind="mergesort").reset_index(drop=True)


def arctic_delisted_codes(start: Optional[str], end: Optional[str], active_codes: Iterable[str],
                          lib=None) -> list[str]:
    """窗口内停止交易、且不在当前股票池(active_codes)里的 A 股代码(6 位) —— 回测补回退市股、去掉幸存者偏差用。
    "停止交易" = 在窗口里最后一个有行情的日子早于整个窗口的最后一个交易日。"""
    from services import arctic_store as st

    lib = lib or st.get_library(st.LIB_CN, create=False)
    d = st.read_panel(st.DAILY, start, end, columns=["close"], lib=lib)
    if d.empty:
        return []
    idx = d.index.to_frame(index=False)
    last = idx.groupby("ts_code")["trade_date"].max()
    end_day = idx["trade_date"].max()
    active = set(active_codes)
    return sorted({ts[:6] for ts, t in last.items() if t < end_day and ts[:6] not in active})


def arctic_trade_dates(start: Optional[str] = None, end: Optional[str] = None, lib=None) -> list[str]:
    """ArcticDB 日线里有数据的交易日('YYYY-MM-DD'),对应原来的 SELECT DISTINCT trade_date。"""
    from services import arctic_store as st

    lib = lib or st.get_library(st.LIB_CN, create=False)
    d = st.read_panel(st.DAILY, start, end, columns=["close"], lib=lib)
    if d.empty:
        return []
    return sorted({t.strftime("%Y-%m-%d") for t in d.index.get_level_values(0).unique()})


def arctic_close_volume_rows(start: str, end: str) -> list[tuple[str, str, float, float]]:
    """[(code, trade_date, close, volume)],按 code、trade_date 排序,close 非空;股票池 = stocks 表 is_active=1。
    对应原来的 SELECT s.code, q.trade_date, q.close, q.volume … WHERE s.is_active = 1。"""
    df = arctic_quotes(start, end, columns=("close", "volume"))
    df = df[df["close"].notna()]
    return list(zip(df["code"], df["trade_date"], df["close"].astype(float), df["volume"].fillna(0).astype(float)))
