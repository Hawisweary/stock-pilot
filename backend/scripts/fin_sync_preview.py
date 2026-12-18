#!/usr/bin/env python3
"""只读:补上财报之后,V5 质量 / 基本面档位、综合分和各组合选股会变多少。不写库。

做法:只读打开主库,把要变的表复制成本连接的 TEMP 表(SQLite 同名时优先用 TEMP 表),财报补在 TEMP 表里;
"前""后"都用现在这份代码、同一天的其它数据重算,差别只来自财报。
用法:cd backend && ../venv-quant/bin/python scripts/fin_sync_preview.py [--limit N] [--portfolios 5,7,11,15,16,17,30,32]
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import statistics
import sys
import types
from collections import Counter
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(globals().get("__file__", "scripts/x")).resolve().parents[1]))

IMPUTED = ("revenue_yoy_q", "cfo_np", "debt_ratio", "quality_tier")  # 和 ml_impute.impute_v5_tables 一致
IND_IDX = "CREATE INDEX temp.ix_{t} ON {t}({c})"


class _Shared:
    """给各模块里的 sqlite3.connect 用:都拿到同一个带 TEMP 表的连接,close / commit 不生效。"""

    def __init__(self, conn):
        self._c = conn

    def __getattr__(self, k):
        return getattr(self._c, k)

    def __setattr__(self, k, v):
        if k == "_c":
            object.__setattr__(self, k, v)
        elif k != "row_factory":
            setattr(self._c, k, v)

    def close(self):
        pass

    def commit(self):
        pass


def open_shadow(db_path: str):
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=60)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA temp_store=MEMORY")
    return conn


def shadow(conn, table: str, where: str = "", index: str = "", unique: str = "") -> None:
    conn.execute(f"DROP TABLE IF EXISTS temp.{table}")
    conn.execute(f"CREATE TEMP TABLE {table} AS SELECT * FROM main.{table} {where}")
    if unique:
        conn.execute(f"CREATE UNIQUE INDEX temp.ux_{table} ON {table}({unique})")
    if index:
        conn.execute(IND_IDX.format(t=table, c=index))


def score_all(conn, qm, v5, ids: list[int], day: str) -> dict[int, dict]:
    """按当前 TEMP 财报算 stock_v5_metrics → V5 分,写进 TEMP 表,返回 {stock_id: 结果}。

    算不出的指标照线上做法填(每日任务在打分前跑 impute_v5:先沿用该股上一次的值):取库里该股最新一行。"""
    from services.ml_impute import is_valid

    cols = ("revenue_yoy_q", "profit_yoy_q", "growth_qoq_delta", "cfo_np", "accrual_ratio", "cfo_yoy",
            "debt_ratio", "debt_vs_industry", "quality_tier", "growth_tier")
    out = {}
    for sid in ids:
        m = qm.compute_stock_v5_metrics(sid, day)
        if m:
            m["_raw_none"] = [k for k in ("quality_tier", "growth_tier") if m.get(k) is None]
            last = conn.execute("SELECT * FROM main.stock_v5_metrics WHERE stock_id=? ORDER BY calc_date DESC LIMIT 1", (sid,)).fetchone()
            for k in IMPUTED:
                if last and not is_valid(m.get(k)):
                    m[k] = last[k]
            conn.execute("DELETE FROM temp.stock_v5_metrics WHERE stock_id=?", (sid,))
            conn.execute(f"INSERT INTO temp.stock_v5_metrics (stock_id, calc_date, {', '.join(cols)}) "
                         f"VALUES ({', '.join('?' * (len(cols) + 2))})", (sid, day, *[m.get(c) for c in cols]))
        r = v5.compute_stock_v5_tiers(sid, conn=conn, calc_date=day)
        out[sid] = {"metrics": m or {}, "composite": r.get("composite_v5"), "tiers": r.get("tiers") or {}}
        conn.execute(
            "UPDATE temp.comprehensive_scores SET quality_score=?, composite_v5=?, veto_status=?, v5_breakdown_json=? WHERE stock_id=?",
            (r.get("quality_score"), r.get("composite_v5"), r.get("veto_status"),
             json.dumps({"tiers": r.get("tiers"), "dim_scores": r.get("dim_scores"), "veto_reasons": r.get("veto_reasons"),
                         "discount_flags": r.get("discount_flags")}, ensure_ascii=False), sid))
    return out


def picks(conn, pf) -> dict[str, str]:
    from services.portfolio_svc import _portfolio_settings
    from services.strategy_registry import normalize_strategy_id
    from services.strategy_selector import select_sector_rebalance, select_top_n_dicts

    s = _portfolio_settings(pf)
    strat = normalize_strategy_id(s["default_strategy"])
    kw = dict(top_n=s["default_top_n"], min_score=s["default_min_score"],
              sector_window=s.get("default_sector_window", 5), per_sector=s.get("default_per_sector", 2))
    if strat == "sector_rotation":
        sel, _, _, err = select_sector_rebalance(conn, **kw)
    else:
        sel, err = select_top_n_dicts(conn=conn, strategy=strat, lookback=s.get("default_lookback", 20),
                                      combination_id=s.get("default_combination_id"), **kw)
    if err:
        print(f"   {pf['id']} {pf['name']}: {err}")
    if strat == "reversal" and len(sel or []) < kw["top_n"]:
        print(f"   {pf['id']} {pf['name']}: 选不满 {kw['top_n']} 只 —— {reversal_shortfall(conn, kw['min_score'])}")
    return {str(x["code"]): str(x["name"]) for x in sel or []}


def reversal_shortfall(conn, min_score: float) -> str:
    """反转策略的候选被哪道条件筛掉:和 strategy_selector._select_reversal 同样的条件,分开数。"""
    from services.score_sql import per_stock_latest_quality_join

    dt = conn.execute("SELECT MAX(date) FROM factor_values WHERE factor_id='F020'").fetchone()[0]
    r = conn.execute(
        f"""SELECT COUNT(*),
                   SUM(cs.quality_score IS NULL),
                   SUM(cs.quality_score IS NOT NULL AND cs.quality_score < 40),
                   SUM(COALESCE(cs.quality_score, 0) >= 40 AND COALESCE(cs.veto_status, '') = 'exclude'),
                   SUM(COALESCE(cs.quality_score, 0) >= 40 AND COALESCE(cs.veto_status, '') != 'exclude')
            FROM factor_values fv JOIN stocks s ON fv.stock_id = s.id {per_stock_latest_quality_join("cs")}
            WHERE fv.factor_id='F020' AND fv.date=? AND s.is_active=1 AND fv.value IS NOT NULL AND fv.value >= ?""",
        (dt, min_score),
    ).fetchone()
    return (f"F020({dt})≥{min_score} 的 {r[0]} 只里:质量分为空 {r[1] or 0},质量分 <40 {r[2] or 0},"
            f"一票否决 {r[3] or 0},剩 {r[4] or 0}")


def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--before-v5-fix", action="store_true", help="多算一组:不含 20261218 两处 V5 修复")
    ap.add_argument("--portfolios", default="5,7,11,15,16,17,30,32")
    a = ap.parse_args(argv)

    import config
    from services import fin_sync as fs
    from services import quality_metrics_calc as qm
    from services import v5_scorer as v5

    conn = open_shadow(config.DB_PATH)
    shared = _Shared(conn)
    qm.sqlite3 = types.SimpleNamespace(**{k: getattr(sqlite3, k) for k in ("Row", "Connection", "OperationalError")},
                                       connect=lambda *_, **__: shared)
    day = conn.execute("SELECT MAX(calc_date) FROM main.comprehensive_scores WHERE composite_v5 IS NOT NULL").fetchone()[0]
    shadow(conn, "financial_reports", unique="stock_id, period_end_date, report_type")
    shadow(conn, "financial_indicators", unique="stock_id, calc_date")
    shadow(conn, "stock_v5_metrics", "WHERE 0", index="stock_id")
    shadow(conn, "comprehensive_scores", f"WHERE calc_date='{day}'", unique="stock_id, calc_date")
    stocks = {r["id"]: (r["code"], r["name"]) for r in conn.execute("SELECT id, code, name FROM stocks WHERE is_active=1 ORDER BY id")}
    ids = list(stocks)[:a.limit] if a.limit else list(stocks)
    pfs = [conn.execute("SELECT * FROM portfolios WHERE id=?", (int(i),)).fetchone() for i in a.portfolios.split(",")]
    pfs = [p for p in pfs if p]

    print(f"评分日 {day},重算 {len(ids)} 只")
    online = {r[0]: r[1] for r in conn.execute("SELECT stock_id, composite_v5 FROM temp.comprehensive_scores")}
    online_m = {r[0]: (r[1], r[2]) for r in conn.execute(
        "SELECT stock_id, quality_tier, growth_tier FROM main.stock_v5_metrics WHERE calc_date=?", (day,))}
    stages = [("线上存的分", {p["id"]: picks(conn, p) for p in pfs})]
    if a.before_v5_fix:
        from services import capital_tier_v5 as cap
        from v5_fix_preview import old_lhb_net, old_single_quarter

        keep = cap._lhb_net_20d, qm._growth_series, qm._metric_single_quarter
        cap._lhb_net_20d, qm._growth_series, qm._metric_single_quarter = old_lhb_net, (lambda series, _all: series), old_single_quarter
        new_rule, qm._quality_tier_from_row = qm._quality_tier_from_row, lambda row: qm._quality_tier(*qm._quality_inputs_from_row(row))
        pre = score_all(conn, qm, v5, ids, day)
        cap._lhb_net_20d, qm._growth_series, qm._metric_single_quarter = keep
        qm._quality_tier_from_row = new_rule
        stages.append(("现在重算,不含 V5 修复", {p["id"]: picks(conn, p) for p in pfs}))
        df = [abs(pre[i]["composite"] - online[i]) for i in ids if online.get(i) is not None and pre[i]["composite"] is not None]
        print(f"现在重算(不含 V5 修复)和线上存的分:差 0.01 以上 {sum(x >= 0.01 for x in df)} 只,差 5 分以上 {sum(x >= 5 for x in df)} 只")
        for n, k in enumerate(("quality_tier", "growth_tier")):
            print(f"   {k} 和线上存的不一样:{sum(i in online_m and pre[i]['metrics'].get(k) != online_m[i][n] for i in ids)} 只")
    new_rule = qm._quality_tier_from_row
    old_rule = lambda row: qm._quality_tier(*qm._quality_inputs_from_row(row))  # 亏损公司的质量分修正之前
    qm._quality_tier_from_row = old_rule
    old = score_all(conn, qm, v5, ids, day)
    if a.before_v5_fix:
        print(f"V5 修复本身:综合分变 {sum(abs(old[i]['composite'] - pre[i]['composite']) >= 0.01 for i in ids if None not in (old[i]['composite'], pre[i]['composite']))} 只")
    old_picks = {p["id"]: picks(conn, p) for p in pfs}
    stages.append(("不补财报", old_picks))

    rows = fs.build_rows(conn, fs.recent_periods(8), as_of=date.today())
    print("── 要写的财报 ──")
    for s in fs.diff(conn, rows):
        print(f"{s['table']:<21} {s['period']} 写 {s['rows']} 行:新增 {s['new']},补空 {s['filled']} 格,改动超过 1% {s['changed']} 格")
    fs.write_rows(conn, rows)  # 只写进 TEMP 表
    new = score_all(conn, qm, v5, ids, day)
    new_picks = {p["id"]: picks(conn, p) for p in pfs}
    stages.append(("补财报", new_picks))
    fin_only = new
    qm._quality_tier_from_row = new_rule
    new = score_all(conn, qm, v5, ids, day)
    new_picks = {p["id"]: picks(conn, p) for p in pfs}
    stages.append(("补财报 + 亏损公司质量分修正", new_picks))
    qd = Counter((fin_only[i]["metrics"].get("quality_tier"), new[i]["metrics"].get("quality_tier")) for i in ids)
    print("── 亏损公司质量分修正(补完财报之后)──")
    print("质量档 旧→新:", {f"{k[0]}→{k[1]}": v for k, v in sorted(qd.items(), key=str) if k[0] != k[1]})
    print(f"综合分变了 {sum(abs((new[i]['composite'] or 0) - (fin_only[i]['composite'] or 0)) >= 0.01 for i in ids)} 只")

    print("── 档位 / 综合分(两项都做,和都不改比)──")
    for key, name in (("quality_tier", "质量"), ("growth_tier", "基本面")):
        d = Counter((new[i]["metrics"].get(key) or 0) - (old[i]["metrics"].get(key) or 0) for i in ids
                    if None not in (new[i]["metrics"].get(key), old[i]["metrics"].get(key)))
        ch = sum(v for k, v in d.items() if k)
        print(f"{name}档位:变了 {ch} 只 / 可比 {sum(d.values())} 只;变化档数 {dict(sorted(d.items()))};"
              f"算不出、沿用上次值的 {sum(key in old[i]['metrics'].get('_raw_none', [key]) for i in ids)} → {sum(key in new[i]['metrics'].get('_raw_none', [key]) for i in ids)} 只")
    both = [i for i in ids if old[i]["composite"] is not None and new[i]["composite"] is not None]
    d = {i: new[i]["composite"] - old[i]["composite"] for i in both}
    print(f"综合分:变了 {sum(abs(x) >= 0.01 for x in d.values())} 只,变化绝对值中位数 {statistics.median(abs(x) for x in d.values()):.1f},"
          f"平均 {statistics.mean(old[i]['composite'] for i in both):.1f} → {statistics.mean(new[i]['composite'] for i in both):.1f}")
    for n in (10, 50, 100):
        top = lambda m: set(sorted(both, key=lambda k: -m[k]["composite"])[:n])
        print(f"   前 {n} 名里换掉 {len(top(old) - top(new))} 只")
    for i in sorted(both, key=lambda k: d[k])[:5] + sorted(both, key=lambda k: d[k])[-5:]:
        print(f"   {stocks[i][0]} {stocks[i][1]}: {old[i]['composite']:.1f} → {new[i]['composite']:.1f}")

    print("── 组合:同一天按旧财报 / 新财报选股 ──")
    for p in pfs:
        o, n = old_picks[p["id"]], new_picks[p["id"]]
        held = {str(r[0]): str(r[1]) for r in conn.execute(
            "SELECT s.code, s.name FROM portfolio_positions pp JOIN stocks s ON s.id=pp.stock_id WHERE pp.portfolio_id=? AND pp.shares>0", (p["id"],))}
        ls = lambda src, keep: "、".join(f"{c}{src[c]}" for c in src if c not in keep) or "无"
        cnt = lambda src, keep: sum(c not in keep for c in src)
        print(f"{p['id']} {p['name']}:持仓 {len(held)} 只")
        prev = None
        for name, pk in stages:
            x = pk[p["id"]]
            print(f"   [{name}] 选 {len(x)} 卖 {cnt(held, x)} 买 {cnt(x, held)}" + (f",比上一行换 {cnt(prev, x)} 只" if prev is not None else ""))
            prev = x
        print(f"   全部上线后卖出:{ls(held, n)}")
        print(f"   全部上线后买入:{ls(n, held)}")
        print(f"   和都不改比,不再入选:{ls(o, n)}")
        print(f"   和都不改比,新入选:{ls(n, o)}")
    conn.close()


if __name__ == "__main__":
    main()
