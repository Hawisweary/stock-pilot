"""因子合成 — equal / ic_ir / rolling_optimal,默认 gated(AFR_FACTOR_MERGE_ENABLED)。

P16 改法 5(12/9):
- 合成前每个因子按当天截面 z-score(以前直接加原始值,RSI 0–100 这类量纲大的因子主导整个合成)
- 权重带符号(IR 为负的因子反向用;以前取 |IR|,负向因子会把合成拉反)
- ic_ir 权重只用检验段之前的数据定,结果里报告检验段上 ic_ir 合成和等权合成的 Rank IC / NW t
  (services.factor_oos.ic_ir_weights_oos);rolling_optimal 只用最近 window 期,本来就是只看过去
"""
from __future__ import annotations

import json
import math
import sqlite3
from datetime import date
from typing import List, Optional

from config import DB_PATH, FACTOR_MERGE_ENABLED
from services.factor_factory import init_factor_store, _upsert_factor
from services.factor_ids import merge_output_id
from services.ic_engine import analyze_factor_id

MIN_SAMPLE_DAYS = 60
MIN_STOCKS = 30


def _check_sample(factor_ids: List[str]) -> Optional[str]:
    conn = sqlite3.connect(DB_PATH)
    days = conn.execute(
        """SELECT COUNT(DISTINCT date) FROM factor_values WHERE factor_id=?""",
        (factor_ids[0],),
    ).fetchone()[0]
    stocks = conn.execute(
        """SELECT COUNT(DISTINCT stock_id) FROM factor_values WHERE factor_id=? AND date=(
            SELECT MAX(date) FROM factor_values WHERE factor_id=?)""",
        (factor_ids[0], factor_ids[0]),
    ).fetchone()[0]
    conn.close()
    if days < MIN_SAMPLE_DAYS or stocks < MIN_STOCKS:
        return f"insufficient_sample: days={days}, stocks={stocks} (need {MIN_SAMPLE_DAYS}/{MIN_STOCKS})"
    return None


def _latest_values(conn, factor_ids: List[str], latest: str) -> dict:
    ph = ",".join("?" * len(factor_ids))
    out: dict = {f: {} for f in factor_ids}
    for sid, fid, v in conn.execute(
        f"""SELECT fv.stock_id, fv.factor_id, fv.value FROM factor_values fv
            JOIN stocks s ON s.id = fv.stock_id
            WHERE s.is_active=1 AND fv.date=? AND fv.factor_id IN ({ph}) AND fv.value IS NOT NULL""",
        (latest, *factor_ids),
    ):
        out[fid][sid] = float(v)
    return out


def _write_merged(conn, factor_ids: List[str], weights: dict, name: str, formula_tag: str,
                  meta: dict) -> dict:
    """最新一天:每个因子截面 z-score 后按 Σ w·z / Σ|w|(只算有值的)合成,写 factor_values。"""
    from services.factor_oos import zscore_values

    # 输入因子都有值的最新一天(以前取全表最大日期,别的因子多出一天就合成为空)
    ph = ",".join("?" * len(factor_ids))
    latest = conn.execute(
        f"SELECT date FROM factor_values WHERE factor_id IN ({ph}) GROUP BY date "
        "HAVING COUNT(DISTINCT factor_id)=? ORDER BY date DESC LIMIT 1", (*factor_ids, len(factor_ids)),
    ).fetchone()
    latest = latest[0] if latest else None
    if not latest:
        conn.close()
        return {"error": "无因子数据"}
    out_id, created_new = merge_output_id(conn, name, formula_tag)
    z = {f: zscore_values(v) for f, v in _latest_values(conn, factor_ids, latest).items()}
    sids = set().union(*[set(v) for v in z.values()]) if z else set()
    count = 0
    for sid in sorted(sids):
        num = den = 0.0
        for fid, w in weights.items():
            v = z.get(fid, {}).get(sid)
            if v is not None:
                num += v * w
                den += abs(w)
        if den > 0:
            _upsert_factor(conn, sid, latest, out_id, num / den)
            count += 1
    # 空壳防护:本次新建但无任何值写入 → 删掉注册孤儿(输入因子当日无数据)
    if count == 0:
        if created_new:
            conn.execute("DELETE FROM factor_registry WHERE factor_id=?", (out_id,))
        conn.commit()
        conn.close()
        return {"error": "合成结果为空(输入因子当日无数据),未创建因子"}
    meta = {**meta, "inputs": factor_ids, "date": latest, "created": date.today().isoformat(),
            "standardize": "cross_section_zscore"}
    conn.execute("UPDATE factor_registry SET formula=? WHERE factor_id=?",
                 (json.dumps(meta, ensure_ascii=False), out_id))
    conn.commit()
    conn.close()
    return {"factor_id": out_id, "name": name, "method": meta["method"], "weights": weights,
            "merged_count": count, "meta": meta}


def merge_factors_equal(factor_ids: List[str], name: str) -> dict:
    if not FACTOR_MERGE_ENABLED:
        return {"error": "AFR_FACTOR_MERGE_ENABLED=false"}
    err = _check_sample(factor_ids)
    if err:
        return {"error": err, "reason": err}
    w = {f: 1.0 / len(factor_ids) for f in factor_ids}
    # 同名、F900+ 的合成因子沿用;落在内置段(历史撞号)或 F032–F899 重复的旧行不沿用
    return _write_merged(init_factor_store(), factor_ids, w, name,
                         f"equal({','.join(factor_ids)})", {"method": "equal"})


def merge_factors_rolling_optimal(factor_ids: List[str], name: str, window: int = 30, forward_days: int = 20) -> dict:
    """滚动窗口 IC 最优权重合成(近 window 期 IR,带符号)"""
    if not FACTOR_MERGE_ENABLED:
        return {"error": "AFR_FACTOR_MERGE_ENABLED=false"}
    err = _check_sample(factor_ids)
    if err:
        return {"error": err, "reason": err}

    raw = {}
    for fid in factor_ids:
        r = analyze_factor_id(fid, forward_days=forward_days, max_dates=window)
        series = r.get("ic_series") or []
        recent = [x["ic"] for x in series[-window:]]
        if len(recent) >= 5:
            mean_ic = sum(recent) / len(recent)
            std = math.sqrt(sum((x - mean_ic) ** 2 for x in recent) / max(len(recent) - 1, 1)) or 0.01
            raw[fid] = mean_ic / std
        else:
            raw[fid] = float(r.get("ir") or 0)
    tot = sum(abs(v) for v in raw.values())
    weights = {k: v / tot for k, v in raw.items()} if tot > 0 else {k: 1.0 / len(raw) for k in raw}
    return _write_merged(init_factor_store(), factor_ids, weights, name,
                         f"rolling_opt({','.join(factor_ids)},w={window})",
                         {"method": "rolling_optimal", "weights": weights, "window": window})


def merge_factors_ic_ir(factor_ids: List[str], name: str, forward_days: int = 20) -> dict:
    """IC_IR 加权:权重只用检验段之前的数据定,报告检验段上 vs 等权(P16 改法 5)。"""
    if not FACTOR_MERGE_ENABLED:
        return {"error": "AFR_FACTOR_MERGE_ENABLED=false"}
    err = _check_sample(factor_ids)
    if err:
        return {"error": err, "reason": err}
    from services.factor_oos import ic_ir_weights_oos

    oos = ic_ir_weights_oos(factor_ids, forward_days=forward_days)
    if oos.get("error"):
        return {"error": oos["error"]}
    r = _write_merged(init_factor_store(), factor_ids, oos["weights"], name,
                      f"ic_ir({','.join(factor_ids)})",
                      {"method": "ic_ir", "weights": oos["weights"], "fit_end": oos["fit_end"],
                       "test_start": oos["test_start"]})
    if "error" not in r:
        r["oos"] = oos
    return r
