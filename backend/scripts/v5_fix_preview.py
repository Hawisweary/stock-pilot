"""只读:V5 两处算错修好前后,同一天的分数差多少(不写库)。

① 近 20 天龙虎榜:旧算法从该股自己最后一次上榜那天往前数,新算法从评分日往前数。
② 单季增速:旧算法把 q2 / q3 单季行当累计又减了一次(只影响有单季行的少数股票)。
用法:cd backend && ../venv-quant/bin/python scripts/v5_fix_preview.py [--limit N]
"""
from __future__ import annotations

import argparse
import sqlite3
import statistics
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def old_lhb_net(conn, stock_id, as_of=None):
    """修之前的算法,只用来对比。"""
    last = conn.execute("SELECT MAX(trade_date) FROM lhb_daily WHERE stock_id=?", (stock_id,)).fetchone()[0]
    if not last:
        return None
    v = conn.execute("SELECT SUM(net_buy) FROM lhb_daily WHERE stock_id=? AND trade_date >= date(?, '-20 days')", (stock_id, last)).fetchone()[0]
    return None if v is None else float(v)


def old_single_quarter(row, series, field):
    """修之前的算法,只用来对比。"""
    from services import quality_metrics_calc as qm

    prev = qm._find_prev_cumulative_quarter(row, series)
    return row.get(field) if prev is None else qm._single_quarter_value(row.get(field), prev.get(field))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()

    from db_util import connect_db
    from services import capital_tier_v5 as cap
    from services import quality_metrics_calc as qm
    from services import v5_scorer
    from services.v5_scorer import compute_stock_v5_tiers, latest_trading_date

    conn = connect_db(ro=True)
    conn.row_factory = sqlite3.Row
    as_of = latest_trading_date()
    stocks = conn.execute("SELECT id, code, name FROM stocks WHERE is_active=1 ORDER BY id").fetchall()
    if args.limit:
        stocks = stocks[:args.limit]
    new_lhb = cap._lhb_net_20d
    print(f"评分日 {as_of},股票 {len(stocks)} 只;龙虎榜最新 {conn.execute('SELECT MAX(trade_date) FROM lhb_daily').fetchone()[0]}")

    diffs, changed = [], Counter()
    old_all, new_all = {}, {}
    for s in stocks:
        cap._lhb_net_20d = old_lhb_net
        a = compute_stock_v5_tiers(s["id"], conn=conn, calc_date=as_of)
        cap._lhb_net_20d = new_lhb
        b = compute_stock_v5_tiers(s["id"], conn=conn, calc_date=as_of)
        changed["旧:用到龙虎榜"] += a["capital_breakdown"]["sub_tiers"]["lhb"] is not None
        changed["新:用到龙虎榜"] += b["capital_breakdown"]["sub_tiers"]["lhb"] is not None
        changed["资金面没数(旧)"] += a["tiers"]["capital"] is None
        changed["资金面没数(新)"] += b["tiers"]["capital"] is None
        changed["资金面档位变了"] += a["tiers"]["capital"] != b["tiers"]["capital"]
        old_all[s["id"]], new_all[s["id"]] = a["composite_v5"], b["composite_v5"]
        d = b["composite_v5"] - a["composite_v5"]
        if abs(d) >= 0.01:
            diffs.append((d, s["code"], s["name"], a["composite_v5"], b["composite_v5"], a["tiers"]["capital"], b["tiers"]["capital"]))
    print("① 龙虎榜:", dict(changed))
    print(f"   总分变了 {len(diffs)} 只" + (f",变化中位数(绝对值){statistics.median(abs(d[0]) for d in diffs):.1f} 分" if diffs else ""))
    for n in (10, 50, 100):
        top = lambda m: set(sorted(m, key=lambda k: -m[k])[:n])
        print(f"   前 {n} 名里换掉 {len(top(old_all) - top(new_all))} 只")
    diffs.sort()
    for d in diffs[:5] + diffs[-5:]:
        print(f"   {d[1]} {d[2]}: {d[3]} → {d[4]}(资金面 {d[5]} → {d[6]})")

    single = {r[0] for r in conn.execute("SELECT DISTINCT stock_id FROM financial_reports WHERE report_type IN ('q1','q2','q3')")}
    plain = [s["id"] for s in stocks if s["id"] not in single][:100]
    new_fns = qm._growth_series, qm._metric_single_quarter
    n_val = n_tier = plain_changed = 0
    for s in [s for s in stocks if s["id"] in single or s["id"] in plain]:
        qm._growth_series, qm._metric_single_quarter = (lambda series, _all: series), old_single_quarter
        o = qm.compute_stock_v5_metrics(s["id"], as_of)
        qm._growth_series, qm._metric_single_quarter = new_fns
        m = qm.compute_stock_v5_metrics(s["id"], as_of)
        if not o or not m:
            continue
        diff = any(m[k] != o[k] for k in ("revenue_yoy_q", "profit_yoy_q", "growth_qoq_delta"))
        if s["id"] not in single:
            plain_changed += diff
            continue
        n_val += diff
        n_tier += m["growth_tier"] != o["growth_tier"]
        if diff and n_val <= 8:
            print(f"   {s['code']} {s['name']}: 营收 {o['revenue_yoy_q']} → {m['revenue_yoy_q']},利润 {o['profit_yoy_q']} → {m['profit_yoy_q']},档位 {o['growth_tier']} → {m['growth_tier']}")
    print(f"② 单季增速:有单季行 {len(single)} 只,增速变了 {n_val} 只,档位变了 {n_tier} 只;没有单季行的抽 {len(plain)} 只,变了 {plain_changed} 只(应为 0)")
    conn.close()


if __name__ == "__main__":
    main()
