"""研究层读技术因子:SQLite factor_values 还是 ArcticDB factor_tech(D7 第 2 批读取方)。

开关 `AFR_FACTOR_ENGINE=arctic`(默认 sqlite,不设就和以前完全一样)。和第 1 批的 `AFR_RESEARCH_ENGINE`
分开,两批可以分别打开 / 回退。只换 services/factor_panel.FACTOR_IDS 里的技术因子,其他因子照旧读 SQLite。

和 SQLite 的差别(都是有意的):
- 值是全精度(SQLite 存 round(…, 2));F023 / F031 是标准 Wilder ADX(v2)
- 成交量类因子(F011、F025、F027)用的是统一按"股"记的量(SQLite 手 / 股混用)
- 只取 `stocks` 表里有的股票(含已停用的),和 SQLite 一样;默认只取最近 AFR_FACTOR_HISTORY_DAYS 个交易日
  (默认 250,和 SQLite 的保留天数相同),要长历史另给 days
"""
from __future__ import annotations

import os
import sqlite3
from datetime import timedelta

from services import factor_panel as fp

FACTOR_TECH = "factor_tech"


def use_factor_tech() -> bool:
    return os.getenv("AFR_FACTOR_ENGINE", "sqlite").strip().lower() == "arctic"


def covers(factor_id: str) -> bool:
    return factor_id in fp.FACTOR_IDS


def factor_rows(factor_id: str, days: int | None = None, lib=None, db_path: str | None = None) -> list[dict]:
    """→ [{stock_id, code, date('YYYY-MM-DD'), value}],按日期升序,去掉空值(同 ic_engine._load_factor_rows)。"""
    import config
    from services import arctic_store as st

    days = days or int(os.getenv("AFR_FACTOR_HISTORY_DAYS", "250"))
    lib = lib or st.get_library(st.LIB_CN, create=False)
    last = st.last_date(FACTOR_TECH, lib)
    if last is None:
        return []
    start = last - timedelta(days=int(days * 1.6) + 10)
    df = st.read_panel(FACTOR_TECH, start, last, columns=[factor_id], lib=lib)
    s = df[factor_id].dropna()
    dates = s.index.get_level_values(0).unique().sort_values()
    if len(dates) > days:
        s = s[s.index.get_level_values(0) >= dates[-days]]
    conn = sqlite3.connect(db_path or config.DB_PATH)
    try:
        ids = {str(c): int(i) for c, i in conn.execute("SELECT code, id FROM stocks").fetchall() if c}
    finally:
        conn.close()
    out = []
    for (d, ts), v in s.items():
        sid = ids.get(ts[:6])
        if sid is not None:
            out.append({"stock_id": sid, "code": ts[:6], "date": d.strftime("%Y-%m-%d"), "value": float(v)})
    return out
