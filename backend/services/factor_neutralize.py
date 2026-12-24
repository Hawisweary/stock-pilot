"""因子中性化 — 行业 + 市值横截面回归残差"""
from __future__ import annotations

import json
import logging
import sqlite3
from typing import Optional

import numpy as np
import pandas as pd

from config import DB_PATH

logger = logging.getLogger(__name__)

NEUTRAL_SUFFIX = "_N"


def _load_cross_section(conn: sqlite3.Connection, factor_id: str, calc_date: str) -> pd.DataFrame:
    """当天截面:索引 stock_id,列 value / industry / log_mv。市值取当天及以前最近一次(以前取最新的,算历史日期时等于偷看未来)。"""
    df = pd.read_sql_query(
        """SELECT fv.stock_id, fv.value, s.code, COALESCE(s.industry_sw, s.industry) AS industry,
                  (SELECT vs.market_cap FROM valuation_snapshots vs
                   WHERE vs.stock_id=s.id AND vs.market_cap > 0 AND substr(vs.as_of_date, 1, 10) <= ?
                   ORDER BY vs.as_of_date DESC LIMIT 1) AS mcap
           FROM factor_values fv JOIN stocks s ON fv.stock_id = s.id
           WHERE fv.factor_id=? AND fv.date=? AND fv.value IS NOT NULL""",
        conn, params=(calc_date, factor_id, calc_date), index_col="stock_id")
    df["log_mv"] = np.log(df["mcap"].astype(float))
    df["industry"] = df["industry"].replace("", None)
    hist = _industry_then(calc_date)
    if hist is not None:
        df["industry"] = df["code"].map(hist).fillna(df["industry"])
    return df.drop(columns=["mcap"])


def _industry_then(day: str) -> Optional[pd.Series]:
    """当时的申万一级行业(6 位代码 → 行业名)。ArcticDB 没有这张表时返回 None,用现在的行业。"""
    try:
        from services import arctic_store as st
        from services.cn_reference import sw_industry_on

        d = sw_industry_on(day, lib=st.get_library(st.LIB_CN, create=False))
        return None if d.empty else pd.Series(d["l1_name"].to_numpy(), index=[c[:6] for c in d.index]).groupby(level=0).last()
    except Exception:  # noqa: BLE001 — 没有 ArcticDB(测试、开发机)时不影响中性化
        logger.warning("读不到历史行业,中性化改用当前行业", exc_info=True)
        return None


def neutral_section(df: pd.DataFrame) -> pd.Series:
    """去极值(中位数 ± 5 倍 MAD)→ 对 行业 + ln(市值) 回归取残差,口径同 research_clean。没有市值的为空。"""
    from services.research_clean import UNKNOWN_IND, clip_mad, neutral_row

    y = clip_mad(df["value"].astype(float).to_frame().T).to_numpy()[0]
    return pd.Series(neutral_row(y, df["industry"].fillna(UNKNOWN_IND).to_numpy(str), df["log_mv"].to_numpy(float)), index=df.index)


def neutralize_factor(
    source_factor_id: str,
    output_factor_id: Optional[str] = None,
    output_name: Optional[str] = None,
    max_dates: Optional[int] = 60,
) -> dict:
    """对历史截面做行业+市值中性化，写入新因子。"""
    from services.factor_factory import _upsert_factor, init_factor_store

    conn = init_factor_store()
    out_id = output_factor_id or f"{source_factor_id}{NEUTRAL_SUFFIX}"
    out_name = output_name or f"{source_factor_id}_neutral"

    conn.execute(
        "INSERT OR IGNORE INTO factor_registry (factor_id, name, category, formula) VALUES (?,?,?,?)",
        (out_id, out_name, "中性化", json.dumps({"source": source_factor_id}, ensure_ascii=False)),
    )

    dates = [
        r[0]
        for r in conn.execute(
            """SELECT DISTINCT date FROM factor_values WHERE factor_id=?
               ORDER BY date DESC LIMIT ?""",
            (source_factor_id, max_dates or 9999),
        ).fetchall()
    ]
    dates = sorted(dates)
    snap = None
    if len(dates) > 1:                                      # 只算最新一天是每日任务,不留底
        from services.factor_snapshot import compare, take

        conn.commit()                                       # 留底时不占写锁
        snap = take(conn, [out_id], f"重新中性化 {source_factor_id}", since=dates[0])
    writes = 0
    for dt in dates:
        for sid, res in neutral_section(_load_cross_section(conn, source_factor_id, dt)).dropna().items():
            _upsert_factor(conn, int(sid), dt, out_id, float(res))
            writes += 1

    conn.commit()
    changes = compare(conn, snap) if snap else None
    conn.close()
    return {
        "source_factor_id": source_factor_id,
        "changes": changes,
        "output_factor_id": out_id,
        "dates_processed": len(dates),
        "cells_written": writes,
    }


def neutralize_factor_latest(source_factor_id: str) -> dict:
    conn = sqlite3.connect(DB_PATH)
    dt = conn.execute(
        "SELECT MAX(date) FROM factor_values WHERE factor_id=?", (source_factor_id,)
    ).fetchone()[0]
    conn.close()
    if not dt:
        return {"error": "无因子数据"}
    return neutralize_factor(source_factor_id, max_dates=1)
