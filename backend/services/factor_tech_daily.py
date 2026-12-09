"""每日技术因子改从 ArcticDB factor_tech 写进 SQLite(D7 第 2 批第 ③ 项,2026-12-08)。

开关 `AFR_FACTOR_DAILY_SOURCE=arctic`(默认 sqlite,不设就和以前完全一样)。

以前每日"因子"一步对每只股票查 260 根 K 线、逐只算 F009–F031 写 factor_values(SQLite 混存价、量手 / 股混用、
F023 / F031 用的是时间倒过来的 ADX);"因子历史"一步缺哪天再逐只补。factor_tech 每天在"ArcticDB技术因子"
一步已经算好了(复权价、量统一按股、F023 / F031 用标准 Wilder ADX v2)。打开开关后:
- factor_panel.FACTOR_IDS 里的因子直接从 factor_tech 当天那一行取,按 2 位小数写进 factor_values(和以前同精度,
  宽表同步写),SQLite 里所有读技术因子的地方(评分、选股、因子合成、因子页)看到的就是新口径
- F029 / F030(融资余额变化)不在 factor_tech 里,照旧从 eastmoney_margin 算
- factor_tech 没有这一天(当天"ArcticDB技术因子"失败或还没回算)→ 返回 None,调用方退回原来的逐只计算

打开前后的值会变(成交量类、F023 / F031 变化最大),评分 / 选股 / 调仓会跟着变,所以默认关,和评分开关一样看主机对比再定。
"""
from __future__ import annotations

import math
import os
import sqlite3
from typing import Iterable, Optional

MARGIN_IDS = ("F029", "F030")


def use_daily_from_tech() -> bool:
    return os.getenv("AFR_FACTOR_DAILY_SOURCE", "sqlite").strip().lower() == "arctic"


def tech_day(dt: str, lib=None) -> Optional[dict[str, dict[str, float]]]:
    """factor_tech 在 dt 这一天的值 → {6 位代码: {factor_id: value}};这一天没有数据返回 None。"""
    import pandas as pd

    from services import arctic_store as st
    from services import factor_panel as fp
    from services.factor_tech import FACTOR_TECH

    lib = lib or st.get_library(st.LIB_CN, create=False)
    ts = pd.Timestamp(dt)
    df = st.read_panel(FACTOR_TECH, ts, ts, columns=list(fp.FACTOR_IDS), lib=lib)
    if df is None or df.empty:
        return None
    out: dict[str, dict[str, float]] = {}
    for (_, code), row in df.iterrows():
        vals = {fid: float(v) for fid, v in row.items() if v is not None and not (isinstance(v, float) and math.isnan(v))}
        if vals:
            out[str(code)[:6]] = vals
    return out or None


def _margin_values(conn: sqlite3.Connection, sid: int, dt: str) -> dict[str, float]:
    from services.ohlcv_technical_factors import _margin_change

    try:
        margins = [r[0] for r in conn.execute(
            "SELECT margin_balance FROM eastmoney_margin WHERE stock_id=? AND date <= ? ORDER BY date DESC LIMIT 21",
            (sid, dt)).fetchall()]
    except sqlite3.OperationalError:
        return {}
    out = {}
    for fid, lag in (("F029", 5), ("F030", 20)):
        v = _margin_change(margins, lag)
        if v is not None:
            out[fid] = v
    return out


def write_day(conn: sqlite3.Connection, dt: str, stock_ids: Iterable[int], code_map: dict[int, str] | None = None,
              lib=None, day: dict | None = None, commit_every: int = 500) -> Optional[int]:
    """把 dt 这天的技术因子写进 factor_values(+ 宽表)。factor_tech 没有这天返回 None(调用方退回逐只计算)。"""
    from services.factor_factory import _upsert_factor

    day = day if day is not None else tech_day(dt, lib)
    if not day:
        return None
    sids = list(stock_ids)
    if code_map is None:
        code_map = {}
    missing = [s for s in sids if s not in code_map]
    for i in range(0, len(missing), 900):
        chunk = missing[i:i + 900]
        code_map.update({r[0]: r[1] for r in conn.execute(
            f"SELECT id, code FROM stocks WHERE id IN ({','.join('?' * len(chunk))})", chunk)})
    n = 0
    for k, sid in enumerate(sids, 1):
        vals = dict(day.get(str(code_map.get(sid) or "")[:6], {}))
        if vals:  # 和以前一样:K 线不够(factor_tech 这只没有值)就不写融资因子
            vals.update(_margin_values(conn, sid, dt))
        for fid, v in vals.items():
            _upsert_factor(conn, sid, dt, fid, v)
            n += 1
        if k % commit_every == 0:
            conn.commit()
    conn.commit()
    return n
