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
    """按当前 TEMP 财报算 stock_v5_metrics → V5 分,写进 TEMP 表,返回 {stock_id: 结果}。"""
    cols = ("revenue_yoy_q", "profit_yoy_q", "growth_qoq_delta", "cfo_np", "accrual_ratio", "cfo_yoy",
            "debt_ratio", "debt_vs_industry", "quality_tier", "growth_tier")
    out = {}
    for sid in ids:
        m = qm.compute_stock_v5_metrics(sid, day)
        if m:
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
    return {str(x["code"]): str(x["name"]) for x in sel or []}


def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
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
    old = score_all(conn, qm, v5, ids, day)
    old_picks = {p["id"]: picks(conn, p) for p in pfs}

    rows = fs.build_rows(conn, fs.recent_periods(8), as_of=date.today())
    print("── 要写的财报 ──")
    for s in fs.diff(conn, rows):
        print(f"{s['table']:<21} {s['period']} 写 {s['rows']} 行:新增 {s['new']},补空 {s['filled']} 格,改动超过 1% {s['changed']} 格")
    fs.write_rows(conn, rows)  # 只写进 TEMP 表
    new = score_all(conn, qm, v5, ids, day)
    new_picks = {p["id"]: picks(conn, p) for p in pfs}

    print("── 档位 / 综合分 ──")
    for key, name in (("quality_tier", "质量"), ("growth_tier", "基本面")):
        d = Counter((new[i]["metrics"].get(key) or 0) - (old[i]["metrics"].get(key) or 0) for i in ids
                    if None not in (new[i]["metrics"].get(key), old[i]["metrics"].get(key)))
        ch = sum(v for k, v in d.items() if k)
        print(f"{name}档位:变了 {ch} 只 / 可比 {sum(d.values())} 只;变化档数 {dict(sorted(d.items()))};"
              f"没数 {sum(old[i]['metrics'].get(key) is None for i in ids)} → {sum(new[i]['metrics'].get(key) is None for i in ids)} 只")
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
        print(f"{p['id']} {p['name']}:持仓 {len(held)} 只 | 不补财报 卖 {cnt(held, o)} 买 {cnt(o, held)} | 补财报 卖 {cnt(held, n)} 买 {cnt(n, held)} | 两次选股差 {cnt(o, n)} 只(选 {len(o)} → {len(n)})")
        print(f"   补财报后卖出:{ls(held, n)}")
        print(f"   补财报后买入:{ls(n, held)}")
        print(f"   因财报不再入选:{ls(o, n)}")
        print(f"   因财报新入选:{ls(n, o)}")
    conn.close()


if __name__ == "__main__":
    main()
