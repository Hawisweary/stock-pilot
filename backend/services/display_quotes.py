"""页面显示用的个股日线:SQLite 还是 ArcticDB(D7 读取方迁移第 3 批第 ① 组:显示类历史)。

开关 `AFR_DISPLAY_ENGINE=arctic`(默认 sqlite,不设就和以前完全一样)。和研究层(`AFR_RESEARCH_ENGINE`)、
因子(`AFR_FACTOR_ENGINE`)的开关分开,可以单独打开 / 回退。

ArcticDB 的好处:原始价没有被改写(SQLite 约 300 只的历史开高低收被改写成前复权、和原始价混在一起),
成交量统一按"股"(SQLite 手 / 股混用),停牌日没有行。显示时默认**前复权**(以最新一个复权因子为基准,
K 线连续、均线 / MACD 不被除权缺口打断);`adjust="none"` 给原始价,`"hfq"` 给后复权。
ArcticDB 还没写进去的最近几天(双写失败 / 还没跑)用 SQLite 的行补上,按原始价、复权因子视同不变。
"""
from __future__ import annotations

import os
import sqlite3

COLS = ["open", "high", "low", "close", "volume"]


def use_arctic_display() -> bool:
    return os.getenv("AFR_DISPLAY_ENGINE", "sqlite").strip().lower() == "arctic"


def daily_bars(stock_id: int, adjust: str | None = "qfq", db_path: str | None = None, lib=None) -> list[dict]:
    """→ [{trade_date('YYYY-MM-DD'), open, high, low, close, volume}],日期升序,只含有收盘价的行。"""
    import config
    from services import arctic_store as st

    adj = None if adjust in (None, "", "none", "raw") else adjust
    conn = sqlite3.connect(db_path or config.DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        row = conn.execute("SELECT code FROM stocks WHERE id=?", (stock_id,)).fetchone()
        if not row:
            return []
        code = str(row["code"])
        lib = lib or st.get_library(st.LIB_CN, create=False)
        df = st.read_daily(codes=[code], columns=COLS, adjust=adj, lib=lib)
        out = []
        last = None
        if not df.empty:
            df = df.droplevel("ts_code").sort_index()
            df = df[df["close"].notna()]
            for d, r in df.iterrows():
                out.append({"trade_date": d.strftime("%Y-%m-%d"),
                            **{c: (None if r[c] != r[c] else round(float(r[c]), 4)) for c in COLS}})
            last = out[-1]["trade_date"] if out else None
            scale = 1.0
            if adj == "hfq":                     # 补的天按最后一个复权因子换成后复权
                f = st.read_panel(st.ADJ, codes=[code], columns=["adj_factor"], lib=lib)["adj_factor"].dropna()
                scale = float(f.iloc[-1]) if len(f) else 1.0
        else:
            scale = 1.0
        fill = conn.execute(
            """SELECT trade_date, open, high, low, close, volume FROM stock_daily_quotes
               WHERE stock_id=? AND close IS NOT NULL AND trade_date > ? ORDER BY trade_date""",
            (stock_id, last or ""),
        ).fetchall()
        for r in fill:
            out.append({"trade_date": r["trade_date"],
                        **{c: (None if r[c] is None else (r[c] if c == "volume" else round(float(r[c]) * scale, 4)))
                           for c in COLS}})
        return out
    finally:
        conn.close()
