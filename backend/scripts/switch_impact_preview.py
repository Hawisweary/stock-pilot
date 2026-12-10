"""打开 AFR_TECH_INPUT / AFR_FACTOR_DAILY_SOURCE、改 AFR_V5_TECH_MODE、加 AFR_V5_EXCLUDE 之前,看选股会变多少(只读)。

A. 技术面行情输入:逐只算 SQLite 混合复权(现在)和 ArcticDB 前复权两种输入的技术面档位;
   在最新一天的 V5 评分上只换技术面档位重算综合分(加权 − 短板惩罚,权重按当天市场状态;被否决的股票不动),
   再叠加技术面"照旧 / 反向 / 不计入"三种用法,看 V5 综合分前 5(组合 5)、前 15(指数增强)、前 50 和现在重合多少。
B. 排除条件:现在的综合分前 5 / 15 里有几只会被"高波动 / 量能乱最差 20%"排除。
C. 每日因子来源:双均线(组合 15)用 F031 ≥ 0.5 的金叉股,比较 SQLite 最新一天和 factor_tech 同一天的金叉股集合,
   以及金叉股里按综合分取前 10 的重合。factor_tech 读不到(开发机)就跳过。

用法:cd backend && ../venv-quant/bin/python scripts/switch_impact_preview.py [--limit N] [--report path.json]
只读:SQLite 只读打开,不写库;不改环境变量以外的任何东西(脚本内临时切换 AFR_TECH_INPUT,结束复原)。
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from pathlib import Path
from typing import Callable, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config  # noqa: E402

TOPS = {"综合分前5(组合5)": 5, "前15(指数增强)": 15, "前50": 50}


def composite_after(tiers: dict, new_tech: Optional[int], mode: str, weights: dict, stored: float,
                    veto: Optional[str]) -> float:
    """只换技术面档位 / 用法重算:stored + [f(新档位) − f(原档位)],f = max(0, 加权 − 短板惩罚)。否决股不动。"""
    from services.v5_scorer import _shortboard_penalty, _weighted_base, composite_tiers

    if veto == "exclude":
        return stored

    def f(t):
        return max(0.0, _weighted_base(t, weights) - _shortboard_penalty(t))

    t2 = dict(tiers)
    if new_tech is not None:
        t2["technical"] = new_tech
    return stored + f(composite_tiers(t2, mode)) - f(tiers)


def overlap(a: list, b: list) -> int:
    return len(set(a) & set(b))


def top(scores: dict, n: int) -> list:
    return [k for k, _ in sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))[:n]]


def tech_tiers(ids: list[int]) -> dict[int, tuple[int, int]]:
    """{stock_id: (SQLite 输入档位, ArcticDB 输入档位)}(口径同 tech_input_compare)。"""
    from services import batch_score_compute as bsc
    from services.technical_rule_engine import compute_technical_tier

    old_env = os.environ.get("AFR_TECH_INPUT")
    out = {}
    try:
        for sid in ids:
            os.environ["AFR_TECH_INPUT"] = "sqlite"
            a = bsc._quotes_df_from_db(sid)
            os.environ["AFR_TECH_INPUT"] = "arctic"
            b = bsc._quotes_df_from_db(sid)
            if a is None or b is None:
                continue
            end = min(a.index[-1], b.index[-1])
            a, b = a[a.index <= end], b[b.index <= end]
            if len(a) < 20 or len(b) < 20:
                continue
            out[sid] = (int(compute_technical_tier(a)["final_technical_tier"]),
                        int(compute_technical_tier(b)["final_technical_tier"]))
    finally:
        if old_env is None:
            os.environ.pop("AFR_TECH_INPUT", None)
        else:
            os.environ["AFR_TECH_INPUT"] = old_env
    return out


def part_a(conn, rows: list, tt: dict[int, tuple[int, int]], weights: dict) -> dict:
    stored = {sid: comp for sid, comp, _, _ in rows}
    base_top = {k: top(stored, n) for k, n in TOPS.items()}
    agree = sum(1 for sid, _, tiers, _ in rows if sid in tt and tiers.get("technical") == tt[sid][0])
    res = {"评分日股票数": len(rows), "两种输入都算出档位": len(tt),
           "SQLite 重算档位和库里一致": agree}
    for inp in ("SQLite(现在)", "ArcticDB"):
        for mode in ("asis", "flip", "drop"):
            if inp.startswith("SQLite") and mode == "asis":
                continue
            new = {}
            for sid, comp, tiers, veto in rows:
                nt = tt[sid][1] if (inp == "ArcticDB" and sid in tt) else None
                new[sid] = composite_after(tiers, nt, mode, weights, comp, veto)
            label = f"{inp} 输入 + 技术面{ {'asis': '照旧', 'flip': '反向', 'drop': '不计入'}[mode] }"
            res[label] = {k: overlap(base_top[k], top(new, n)) for k, n in TOPS.items()}
    return res


def part_b(conn, rows: list) -> dict:
    from services.strategy_selector import v5_excluded_ids

    stored = {sid: comp for sid, comp, _, _ in rows}
    out = {}
    for kinds, label in (({"vol"}, "排除高波动"), ({"vstab"}, "排除量能乱"), ({"vol", "vstab"}, "两者都排除")):
        bad = v5_excluded_ids(conn, kinds)
        out[label] = {"排除股数": len(bad),
                      **{k: f"{sum(1 for s in top(stored, n) if s in bad)} 只会被排除" for k, n in TOPS.items() if n <= 15}}
    return out


def part_c(conn, rows: list, tech_loader: Callable) -> dict:
    d = conn.execute("SELECT MAX(date) FROM factor_values WHERE factor_id='F031'").fetchone()[0]
    if not d:
        return {"note": "SQLite 没有 F031"}
    old = {r[0] for r in conn.execute(
        "SELECT stock_id FROM factor_values WHERE factor_id='F031' AND date=? AND value>=0.5", (d,))}
    try:
        tech = tech_loader(d, d, ["F031"])
    except Exception as e:  # noqa: BLE001  开发机没有 factor_tech
        return {"date": d, "note": f"factor_tech 读不到,跳过:{str(e)[:80]}"}
    sid_of = {str(c)[:6]: int(i) for i, c in conn.execute("SELECT id, code FROM stocks").fetchall() if c}
    try:
        day = tech.xs(d, level=0)["F031"].dropna()
    except (KeyError, TypeError):
        return {"date": d, "note": "factor_tech 没有这一天的 F031"}
    new = {sid_of[c] for c, v in day.items() if c in sid_of and v >= 0.5}
    stored = {sid: comp for sid, comp, _, _ in rows}
    t_old = [s for s in top(stored, len(stored)) if s in old][:10]
    t_new = [s for s in top(stored, len(stored)) if s in new][:10]
    return {"date": d, "SQLite 金叉股": len(old), "factor_tech 金叉股": len(new), "两边都是": len(old & new),
            "双均线前10重合": overlap(t_old, t_new)}


def main(argv=None, tech_loader: Optional[Callable] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--limit", type=int, default=0, help="A 部分只算前 N 只(0 = 评分日全部)")
    ap.add_argument("--skip-b", action="store_true")
    ap.add_argument("--report", default=None)
    a = ap.parse_args(argv)

    from scripts.factor_values_repair import arctic_loader
    from services.v5_scorer import _regime_weights

    conn = sqlite3.connect(f"file:{config.DB_PATH}?mode=ro", uri=True, timeout=30)
    try:
        calc = conn.execute("SELECT MAX(calc_date) FROM comprehensive_scores").fetchone()[0]
        rows = []
        for sid, comp, js, veto in conn.execute(
            """SELECT cs.stock_id, cs.composite_v5, cs.v5_breakdown_json, cs.veto_status
               FROM comprehensive_scores cs JOIN stocks s ON s.id = cs.stock_id
               WHERE cs.calc_date=? AND s.is_active=1 AND cs.composite_v5 IS NOT NULL
                 AND cs.v5_breakdown_json IS NOT NULL""", (calc,)):
            tiers = (json.loads(js) or {}).get("tiers") or {}
            if tiers:
                rows.append((int(sid), float(comp), tiers, veto))
        weights = _regime_weights(conn, calc)
        ids = [r[0] for r in rows][: a.limit or None]
        out = {"评分日": calc, "权重(当天市场状态)": {k: round(v, 3) for k, v in weights.items()}}
        out["A 技术面输入 × 用法(和现在名单重合几只)"] = part_a(conn, rows, tech_tiers(ids), weights)
        if not a.skip_b:
            out["B 排除条件(现在名单里)"] = part_b(conn, rows)
        out["C 每日因子来源 F031(双均线)"] = part_c(conn, rows, tech_loader or arctic_loader)
    finally:
        conn.close()
    text = json.dumps(out, ensure_ascii=False, indent=1)
    print(text)
    if a.report:
        Path(a.report).write_text(text, encoding="utf-8")
    print("只读:未写库")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
