"""合成因子方案持久化 + 历史 materialize"""
from __future__ import annotations

import json
import math
import sqlite3
from datetime import date
from typing import Dict, List, Optional

from config import DB_PATH, FACTOR_MERGE_ENABLED
from services.factor_factory import _upsert_factor, init_factor_store
from services.ic_engine import analyze_factor_id

CREATE_SQL = """
CREATE TABLE IF NOT EXISTS factor_combinations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    factor_ids_json TEXT NOT NULL,
    weight_method TEXT NOT NULL DEFAULT 'equal',
    weights_json TEXT,
    output_factor_id TEXT,
    formula_json TEXT,
    created_at TEXT DEFAULT (datetime('now')),
    updated_at TEXT DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_factor_combos_out ON factor_combinations(output_factor_id);
"""


def ensure_tables(conn: Optional[sqlite3.Connection] = None) -> None:
    own = conn is None
    if own:
        conn = sqlite3.connect(DB_PATH)
    conn.executescript(CREATE_SQL)
    conn.commit()
    if own:
        conn.close()


def _allocate_factor_id(conn: sqlite3.Connection) -> str:
    from services.factor_ids import allocate_synthetic_id

    return allocate_synthetic_id(conn)


def _resolve_weights(factor_ids: List[str], method: str, weights: Optional[Dict[str, float]] = None,
                     info: Optional[dict] = None) -> Dict[str, float]:
    """权重带符号、按 Σ|w| 归一(P16 改法 5):IR 为负的因子反向用。
    ic_ir:只用检验段之前的数据定权重(factor_oos.ic_ir_weights_oos),检验段结果放进 info["oos"]。"""
    if weights and method == "custom":
        total = sum(abs(weights.get(fid, 0)) for fid in factor_ids) or 1.0
        return {fid: weights.get(fid, 0) / total for fid in factor_ids}

    if method == "ic_ir":
        from services.factor_oos import ic_ir_weights_oos

        oos = ic_ir_weights_oos(factor_ids, forward_days=20)
        if info is not None:
            info["oos"] = oos
        if not oos.get("error"):
            return dict(oos["weights"])
        n = len(factor_ids) or 1
        return {fid: 1.0 / n for fid in factor_ids}

    if method == "rolling_optimal":
        raw = {}
        for fid in factor_ids:
            r = analyze_factor_id(fid, forward_days=20, max_dates=30)
            series = r.get("ic_series") or []
            recent = [x["ic"] for x in series[-30:]]
            if len(recent) >= 5:
                mean_ic = sum(recent) / len(recent)
                std = math.sqrt(sum((x - mean_ic) ** 2 for x in recent) / max(len(recent) - 1, 1)) or 0.01
                raw[fid] = mean_ic / std
            else:
                raw[fid] = float(r.get("ir") or 0)
        total = sum(abs(v) for v in raw.values())
        if not total > 0:
            return {k: 1.0 / len(raw) for k in raw}
        return {k: v / total for k, v in raw.items()}

    n = len(factor_ids) or 1
    return {fid: 1.0 / n for fid in factor_ids}


def materialize_combination(
    combination_id: int,
    conn: Optional[sqlite3.Connection] = None,
) -> dict:
    """按方案权重回填 factor_values 历史 + 注册 output_factor_id。

    equal / custom:固定权重(不从数据里估)。ic_ir / rolling_optimal:逐日滚动定权、无前视(12/9)——
    每天的权重只用那天之前标签已实现的 IC(factor_oos.walk_forward_weights),历史不够的日子不写值。
    以前用最近 60 / 30 期的 IC 定一套权重回填全部历史,回测这个组合等于提前知道了权重(前视)。
    回填后在整段历史上算合成因子的 Rank IC / NW t —— 滚动定权时这就是样本外结果。"""
    own = conn is None
    if own:
        conn = sqlite3.connect(DB_PATH)
    ensure_tables(conn)
    init_factor_store()

    row = conn.execute(
        "SELECT * FROM factor_combinations WHERE id=?", (combination_id,)
    ).fetchone()
    if not row:
        if own:
            conn.close()
        return {"error": "combination_not_found"}

    cols = [d[1] for d in conn.execute("PRAGMA table_info(factor_combinations)").fetchall()]
    combo = dict(zip(cols, row))
    factor_ids: List[str] = json.loads(combo["factor_ids_json"])
    method = combo["weight_method"]
    weights = json.loads(combo["weights_json"]) if combo.get("weights_json") else None
    dynamic = method in ("ic_ir", "rolling_optimal")
    wmap = {} if dynamic else _resolve_weights(factor_ids, method, weights)

    # 先做只读的部分(读因子面板、算 IC、逐日权重):factor_panels 自己开连接,要在本连接写之前
    ph = ",".join("?" * len(factor_ids))
    _all_dates = [r[0] for r in conn.execute(
        f"SELECT DISTINCT date FROM factor_values WHERE factor_id IN ({ph})", tuple(factor_ids))]
    from services.factor_oos import (daily_rank_ic, entry_lag, factor_panels, ic_stats,
                                     walk_forward_weights, zscore_values)

    import pandas as pd

    FWD = 20
    try:
        # 定权重用的 IC 历史比要回填的日子长(主机 factor_tech 从 2015 年起;至少 750 个有标签的日期)
        panels, fwd = factor_panels(factor_ids, FWD, max_dates=max(750, len(_all_dates) + 60))
    except Exception as e:  # noqa: BLE001 —— 固定权重时 IC 只是附带评估,读不到不影响回填
        if dynamic:
            if own:
                conn.close()
            return {"error": f"读因子 IC 失败,无法逐日定权:{str(e)[:120]}"}
        panels, fwd = {}, pd.DataFrame()
    wf = None
    if dynamic:
        ic_by = {f: daily_rank_ic(panels[f], fwd) for f in factor_ids}
        wf = walk_forward_weights(ic_by, set(_all_dates) | set(fwd.index), method, FWD)
    from services.factor_ids import is_builtin_id

    snap = None
    out_id = combo.get("output_factor_id")
    if not out_id or is_builtin_id(out_id):  # 旧分配法落在内置段(撞号)的换一个 F900+ 编号
        out_id = _allocate_factor_id(conn)
        conn.execute(
            "INSERT INTO factor_registry (factor_id, name, category, formula) VALUES (?,?,?,?)",
            (out_id, combo["name"], "合成", f"combo#{combination_id}"),
        )
        conn.execute(
            "UPDATE factor_combinations SET output_factor_id=?, updated_at=datetime('now') WHERE id=?",
            (out_id, combination_id),
        )
    else:
        # 重新计算:先清掉旧值(逐日定权时前面历史不够的日子不写值,不清的话旧的有前视的值会留在那里)
        from services.factor_snapshot import take

        snap = take(conn, [out_id], f"重新合成 combo#{combination_id}")
        conn.execute("DELETE FROM factor_values WHERE factor_id=?", (out_id,))

    ph = ",".join("?" * len(factor_ids))
    dates = [
        r[0]
        for r in conn.execute(
            f"""SELECT date FROM factor_values WHERE factor_id IN ({ph})
                GROUP BY date HAVING COUNT(DISTINCT factor_id)=? ORDER BY date""",
            (*factor_ids, len(factor_ids)),
        ).fetchall()
    ]

    code_of = {sid: code for sid, code in conn.execute("SELECT id, code FROM stocks")}
    comp: dict = {}
    skipped = 0
    first_weighted = None
    writes = 0
    for di, dt in enumerate(dates):
        if own and di and di % 20 == 0:
            conn.commit()  # 分批提交:回填几百天 × 几千只时不长时间占着写锁(会挡住夜间任务)
        if dynamic:
            row = wf.loc[dt] if dt in wf.index else None
            if row is None or row.isna().any():
                skipped += 1
                continue
            wmap = {f: float(row[f]) for f in factor_ids}
            first_weighted = first_weighted or dt
        wsum = sum(abs(wmap[f]) for f in factor_ids) or 1.0
        # 每个因子当天截面 z-score 后再加权(以前直接加原始值,量纲大的因子主导)
        day: dict = {f: {} for f in factor_ids}
        for sid, fid, v in conn.execute(
            f"SELECT stock_id, factor_id, value FROM factor_values WHERE date=? AND factor_id IN ({ph}) "
            "AND value IS NOT NULL", (dt, *factor_ids),
        ):
            day[fid][sid] = float(v)
        z = {f: zscore_values(day[f]) for f in factor_ids}
        common = set.intersection(*[set(z[f]) for f in factor_ids]) if factor_ids else set()
        for sid in common:
            merged = sum(z[f][sid] * wmap[f] for f in factor_ids) / wsum
            _upsert_factor(conn, sid, dt, out_id, merged)
            writes += 1
            if sid in code_of:
                comp.setdefault(dt, {})[code_of[sid]] = merged

    oos = None
    if comp and not fwd.empty:
        oos = ic_stats(daily_rank_ic(pd.DataFrame.from_dict(comp, orient="index").sort_index(), fwd), FWD)

    formula = {
        "combination_id": combination_id,
        "method": method,
        "inputs": factor_ids,
        "weights": wmap,
        "materialized_dates": len(dates) - skipped,
        "standardize": "cross_section_zscore",
        "weights_mode": "walk_forward" if dynamic else "fixed",
        # 回填历史上的合成因子 Rank IC(20 日);walk_forward 时是样本外,fixed 的 custom 权重若是看过数据定的则不算
        "history_ic": oos,
    }
    if dynamic:
        formula["walk_forward"] = {
            "window": "expanding(min 20)" if method == "ic_ir" else "rolling 30",
            "label_gap_days": FWD + entry_lag(),
            "first_weighted_date": first_weighted,
            "skipped_dates_no_history": skipped,
        }
    conn.execute(
        "UPDATE factor_registry SET formula=? WHERE factor_id=?",
        (json.dumps(formula, ensure_ascii=False), out_id),
    )
    conn.execute(
        "UPDATE factor_combinations SET weights_json=?, formula_json=?, updated_at=datetime('now') WHERE id=?",
        (json.dumps(wmap, ensure_ascii=False), json.dumps(formula, ensure_ascii=False), combination_id),
    )
    from services.factor_snapshot import compare

    if own:
        conn.commit()                                        # 先放开写锁再对比
    changes = compare(conn, snap)
    if own:
        conn.close()
    return {
        "combination_id": combination_id,
        "output_factor_id": out_id,
        "changes": changes,
        "materialized_cells": writes,
        "dates": len(dates) - skipped,
        "weights": wmap,
        "weights_mode": formula["weights_mode"],
        "walk_forward": formula.get("walk_forward"),
        "history_ic": oos,
    }


def create_combination(
    name: str,
    factor_ids: List[str],
    weight_method: str = "equal",
    weights: Optional[Dict[str, float]] = None,
    materialize: bool = True,
) -> dict:
    if not FACTOR_MERGE_ENABLED:
        return {"error": "AFR_FACTOR_MERGE_ENABLED=false"}
    if len(factor_ids) < 2:
        return {"error": "至少选择 2 个因子"}
    if weight_method not in ("equal", "ic_ir", "rolling_optimal", "custom"):
        return {"error": f"未知 weight_method: {weight_method}"}

    ensure_tables()
    conn = sqlite3.connect(DB_PATH)
    # ic_ir / rolling_optimal 要回填时逐日定权(materialize 里算),这里不再先算一遍
    dynamic = weight_method in ("ic_ir", "rolling_optimal")
    wmap = {} if (dynamic and materialize) else _resolve_weights(factor_ids, weight_method, weights)
    conn.execute(
        """INSERT INTO factor_combinations
           (name, factor_ids_json, weight_method, weights_json, formula_json)
           VALUES (?,?,?,?,?)""",
        (
            name,
            json.dumps(factor_ids, ensure_ascii=False),
            weight_method,
            json.dumps(wmap, ensure_ascii=False),
            json.dumps({"inputs": factor_ids, "method": weight_method}, ensure_ascii=False),
        ),
    )
    combo_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
    conn.commit()
    conn.close()

    out = {
        "id": combo_id,
        "name": name,
        "factor_ids": factor_ids,
        "weight_method": weight_method,
        "weights": wmap,
    }
    if materialize:
        out["materialize"] = materialize_combination(combo_id)
        out["output_factor_id"] = out["materialize"].get("output_factor_id")
    return out


def list_combinations(limit: int = 50) -> List[dict]:
    ensure_tables()
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        "SELECT * FROM factor_combinations ORDER BY id DESC LIMIT ?", (limit,)
    ).fetchall()
    conn.close()
    out = []
    for r in rows:
        d = dict(r)
        d["factor_ids"] = json.loads(d.pop("factor_ids_json"))
        d["weights"] = json.loads(d["weights_json"]) if d.get("weights_json") else {}
        out.append(d)
    return out


def get_combination(combination_id: int) -> Optional[dict]:
    ensure_tables()
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    row = conn.execute(
        "SELECT * FROM factor_combinations WHERE id=?", (combination_id,)
    ).fetchone()
    conn.close()
    if not row:
        return None
    d = dict(row)
    d["factor_ids"] = json.loads(d.pop("factor_ids_json"))
    d["weights"] = json.loads(d["weights_json"]) if d.get("weights_json") else {}
    if d.get("formula_json"):
        try:
            d["formula"] = json.loads(d["formula_json"])
        except json.JSONDecodeError:
            d["formula"] = {}
    return d


def delete_combination(combination_id: int) -> dict:
    ensure_tables()
    conn = sqlite3.connect(DB_PATH)
    combo = get_combination(combination_id)
    if not combo:
        conn.close()
        return {"error": "not_found"}
    conn.execute("DELETE FROM factor_combinations WHERE id=?", (combination_id,))
    conn.commit()
    conn.close()
    return {"deleted": combination_id, "output_factor_id": combo.get("output_factor_id")}


def load_factor_score_snap(
    factor_id: str,
    start_str: str,
    end_str: str,
    conn: Optional[sqlite3.Connection] = None,
) -> Dict[str, Dict[str, float]]:
    """code -> calc_date -> score，供回测使用。"""
    own = conn is None
    if own:
        conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        """SELECT s.code, fv.date, fv.value
           FROM factor_values fv
           JOIN stocks s ON fv.stock_id = s.id
           WHERE fv.factor_id=? AND fv.date BETWEEN ? AND ?
           ORDER BY fv.date""",
        (factor_id, start_str, end_str),
    ).fetchall()
    if own:
        conn.close()
    snap: Dict[str, Dict[str, float]] = {}
    for r in rows:
        snap.setdefault(r["code"], {})[r["date"]] = float(r["value"])
    return snap
