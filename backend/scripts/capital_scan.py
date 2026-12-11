#!/usr/bin/env python3
"""P18 策略资金容量扫描(只读,不写库):策略 × 资金档位 × top_n,同一时段同一参数,看收益率随资金规模怎么变。

左端(小资金)下降来自整手买不起、最低佣金;右端(大资金)下降来自成交量上限和冲击成本 = 策略容量。
默认打开成交量上限 10% 和冲击系数 0.5(两个都是估计值,冲击 k 未校准);--volume-cap 0 --impact-k 0 可关掉对照。
容量 = 超额收益比 10 万档少 --drop(默认 20%)时的最小资金档。数据只读一次(参数扫描的共用缓存)。

用法:
  cd backend && python scripts/capital_scan.py [--strategies momentum,turtle,dual_ma] [--days 500]
                [--capitals 2e4,5e4,1e5,3e5,1e6,3e6,1e7,3e7] [--top-n 5,10,20] [--volume-cap 0.1] [--impact-k 0.5]
                [--end 2026-08-31] [--report x.json]
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

BASE_CAPITAL = 100_000.0


def capacity(rows: list[dict], drop: float) -> dict:
    """rows:同一策略 / top_n 下各资金档的结果(含 capital、excess_return_pct)。"""
    base = next((r for r in rows if r["capital"] == BASE_CAPITAL), None)
    if not base or base.get("excess_return_pct") is None:
        return {"capacity": None, "note": "没有 10 万档结果"}
    b = base["excess_return_pct"]
    if b <= 0:
        return {"capacity": None, "note": f"10 万档超额 {b}% 不为正,容量无意义"}
    for r in sorted(rows, key=lambda x: x["capital"]):
        if r["capital"] > BASE_CAPITAL and r.get("excess_return_pct") is not None and r["excess_return_pct"] < b * (1 - drop):
            return {"capacity": r["capital"], "base_excess_pct": b, "at_capacity_excess_pct": r["excess_return_pct"]}
    return {"capacity": None, "base_excess_pct": b, "note": "扫描范围内超额没有掉到阈值以下(容量大于最大档)"}


def main(argv=None) -> int:
    from services import backtest_engine as be

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--strategies", default="momentum,turtle,dual_ma")
    ap.add_argument("--days", type=int, default=500)
    ap.add_argument("--end", default=None)
    ap.add_argument("--capitals", default="2e4,5e4,1e5,3e5,1e6,3e6,1e7,3e7")
    ap.add_argument("--top-n", default="5,10,20")
    ap.add_argument("--volume-cap", type=float, default=0.1)
    ap.add_argument("--impact-k", type=float, default=0.5)
    ap.add_argument("--drop", type=float, default=0.2)
    ap.add_argument("--report", default=None)
    args = ap.parse_args(argv)
    caps = [float(x) for x in args.capitals.split(",")]
    if BASE_CAPITAL not in caps:
        caps = sorted(caps + [BASE_CAPITAL])
    tns = [int(x) for x in args.top_n.split(",")]
    t0 = time.time()
    out: dict = {"params": {**vars(args), "capitals": caps, "top_n": tns,
                            "note": "冲击系数未校准;成交量上限按当日成交额(元)"}, "results": {}}
    token = be._SCAN_MEMO.set({})
    try:
        for strat in args.strategies.split(","):
            out["results"][strat] = {}
            for tn in tns:
                rows = []
                for cap in caps:
                    r = be.run_backtest(days=args.days, top_n=tn, strategy=strat, initial_cash=cap, end_date=args.end,
                                        volume_cap_pct=args.volume_cap or None, impact_k=args.impact_k or None)
                    if "error" in r:
                        rows.append({"capital": cap, "error": r["error"]})
                        continue
                    e = r.get("execution") or {}
                    rows.append({"capital": cap, "ann_return_pct": r.get("annualized_return_pct"),
                                 "excess_return_pct": r.get("excess_return_pct"), "sharpe": r.get("sharpe"),
                                 "max_dd_pct": r.get("max_drawdown_pct"), "idle_cash_pct": e.get("idle_cash_pct_avg"),
                                 "holdings_avg": e.get("holdings_avg"), "costs_over_gross": e.get("costs_over_gross_pnl"),
                                 "costs_pct_of_start": e.get("costs_pct_of_start"),
                                 "impact": (e.get("costs") or {}).get("impact"),
                                 "participation_p95_pct": (e.get("participation_pct") or {}).get("p95"),
                                 "skipped": e.get("skipped")})
                    x = rows[-1]
                    print(f"[{strat} top{tn}] {cap:>12,.0f} 年化 {x['ann_return_pct']}% 超额 {x['excess_return_pct']}% "
                          f"闲置 {x['idle_cash_pct']}% 持股 {x['holdings_avg']} 费用/毛利 {x['costs_over_gross']} "
                          f"成交额占比p95 {x['participation_p95_pct']}%({time.time() - t0:.0f}s)", flush=True)
                cp = capacity([r for r in rows if "error" not in r], args.drop)
                out["results"][strat][str(tn)] = {"rows": rows, **cp}
                print(f"  → 容量 {cp}", flush=True)
    finally:
        be._SCAN_MEMO.reset(token)
    out["seconds"] = round(time.time() - t0)
    if args.report:
        with open(args.report, "w", encoding="utf-8") as fh:
            json.dump(out, fh, ensure_ascii=False, indent=2, default=str)
        print("报告:", args.report)
    print("只读:未写库")
    return 0


if __name__ == "__main__":
    sys.exit(main())
