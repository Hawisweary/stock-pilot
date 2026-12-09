#!/usr/bin/env python3
"""V5 去留的正式检验(只读,标准见 services/d2_eval.py)。

对 V5 综合分和十个维度分别跑三条标准,给出裁决。默认检验期从 2025-07-01(决策表第 9 条"最终检验期")到最新;
V5 评分历史更短时自动从有数据的第一天开始,并在输出里注明。

用法:
  线上早期预警(每月一次;综合分 + 回算不了的四个维度,只看方向,不按它裁决):
    python scripts/v5_d2_evaluation.py --online-watch --report ../data/logs/v5_online_watch_YYYYMM.json
  cd backend && python scripts/v5_d2_evaluation.py [--start 2025-07-01] [--end …] [--horizon 20] [--top-n 20]
                                                  [--universe all|csi300|csi500|csi800|csi1000] [--report x.json]
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import timedelta
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import config  # noqa: E402
from services import d2_eval as de  # noqa: E402

FINAL_TEST_START = "2025-07-01"
ONLINE_WATCH = ("composite_v5", "capital", "policy", "news", "mood")  # 2026-12-09 Harry 定:这四个维度只看线上记录


def load_scores(conn, start: str, end: str, dims: bool = True) -> dict[str, pd.DataFrame]:
    from services.v5_score_query import _parse_dim_score
    from services.v5_scorer import V5_LABELS

    rows = conn.execute(
        """SELECT cs.calc_date, s.code, cs.composite_v5, cs.v5_breakdown_json FROM comprehensive_scores cs
           JOIN stocks s ON s.id = cs.stock_id
           WHERE cs.composite_v5 IS NOT NULL AND cs.calc_date BETWEEN ? AND ?""", (start, end)).fetchall()
    recs = []
    for d, code, comp, raw in rows:
        r = {"date": d, "code": code, "composite_v5": comp}
        if dims:
            for k in V5_LABELS:
                r[k] = _parse_dim_score(raw, k)
        recs.append(r)
    df = pd.DataFrame(recs)
    if df.empty:
        return {}
    cols = ["composite_v5"] + ([k for k in V5_LABELS] if dims else [])
    return {c: df.pivot_table(index="date", columns="code", values=c, aggfunc="last") for c in cols}


def to_trading_dates(sig: pd.DataFrame, tdates: list[str]) -> pd.DataFrame:
    """评分日对齐到它当天或之前最近的交易日(周末算的分归到周五)。"""
    idx = pd.Index(tdates)
    pos = idx.searchsorted(sig.index, side="right") - 1
    keep = pos >= 0
    out = sig[keep].copy()
    out.index = idx[pos[keep]]
    return out.groupby(level=0).last()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--start", default=FINAL_TEST_START)
    ap.add_argument("--end", default=None)
    ap.add_argument("--horizon", type=int, default=20)
    ap.add_argument("--top-n", type=int, default=20)
    ap.add_argument("--cost-bps", type=float, default=30.0, help="一次完整换手的往返成本(基点)")
    ap.add_argument("--universe", default="all")
    ap.add_argument("--no-dims", action="store_true", help="只检验综合分")
    ap.add_argument("--only", default=None, help="只检验这些(逗号分隔,如 composite_v5,capital)")
    ap.add_argument("--online-watch", action="store_true",
                    help="线上早期预警:综合分 + 资金 / 政策 / 新闻 / 情绪,从有 V5 记录的第一天起")
    ap.add_argument("--report", default=None)
    args = ap.parse_args(argv)
    if args.online_watch:
        args.only = args.only or ",".join(ONLINE_WATCH)
        if args.start == FINAL_TEST_START:
            args.start = "2026-01-01"

    from services import arctic_store as st
    from services.backtest_universe import UNIVERSES, load_membership, normalize_universe

    conn = sqlite3.connect(f"file:{config.DB_PATH}?mode=ro", uri=True, timeout=30)
    try:
        end = args.end or conn.execute("SELECT MAX(calc_date) FROM comprehensive_scores WHERE composite_v5 IS NOT NULL"
                                       ).fetchone()[0]
        sigs = load_scores(conn, args.start, end, dims=not args.no_dims)
        industry = {c: i for c, i in conn.execute("SELECT code, industry_sw FROM stocks") if c}
    finally:
        conn.close()
    if args.only:
        keep = set(args.only.split(","))
        sigs = {k: v for k, v in sigs.items() if k in keep}
    if not sigs or "composite_v5" not in sigs and not args.only:
        print(json.dumps({"error": f"{args.start}~{end} 没有 V5 评分"}, ensure_ascii=False))
        return 1
    first = min(v.index.min() for v in sigs.values())

    lib = st.get_library(st.LIB_CN, create=False)
    lo = pd.Timestamp(first) - timedelta(days=420)
    hi = pd.Timestamp(end) + timedelta(days=int(args.horizon * 1.6) + 10)
    px = st.read_daily(lo, hi, columns=["close"], adjust="qfq", lib=lib)["close"]
    close = px.unstack("ts_code")
    close.columns = [str(c)[:6] for c in close.columns]
    close.index = [pd.Timestamp(d).strftime("%Y-%m-%d") for d in close.index]
    b = st.read_panel(st.BASIC, lo, hi, columns=["total_mv", "turnover_rate", "pe_ttm"], lib=lib)
    basic = {}
    for col in ("total_mv", "turnover_rate", "pe_ttm"):
        w = b[col].unstack("ts_code")
        w.columns = [str(c)[:6] for c in w.columns]
        w.index = [pd.Timestamp(d).strftime("%Y-%m-%d") for d in w.index]
        basic[col] = w.reindex(index=close.index, columns=close.columns)
    tdates = list(close.index)

    universe = normalize_universe(args.universe)
    membership = load_membership(universe, first, end, lib=lib) if universe != "all" else None

    sigs = {k: to_trading_dates(v, tdates).reindex(columns=close.columns) for k, v in sigs.items()}
    if membership is not None:
        for k, v in sigs.items():
            mask = pd.DataFrame({d: v.columns.isin(list(membership.members(d))) for d in v.index}, index=v.columns).T
            sigs[k] = v.where(mask)
    dates = sorted(set().union(*[v.index for v in sigs.values()]))
    base, extra = de.baseline_factors(close, basic, industry, dates)
    lag = int(getattr(config, "IC_ENTRY_LAG", 1) or 0)

    from services.v5_scorer import V5_LABELS

    out = {"params": {"start_requested": args.start, "first_score_date": first, "end": end, "horizon": args.horizon,
                      "top_n": args.top_n, "cost_bps": args.cost_bps, "universe": universe, "entry_lag": lag,
                      "signal_dates": len(dates)},
           "results": {}}
    if first > args.start:
        out["params"]["note"] = f"V5 评分历史从 {first} 才有,检验期比要求的 {args.start} 短"
    for k, sig in sigs.items():
        r = de.evaluate(sig, close, base, extra, h=args.horizon, lag=lag, top_n=args.top_n,
                        round_trip_bps=args.cost_bps)
        r["verdict"] = de.verdict(r)
        out["results"][k] = r
        label = "综合分" if k == "composite_v5" else V5_LABELS.get(k, k)
        print(f"[{label}] ① IC {r['c1']['mean_rank_ic']} t {r['c1']['nw_t']} {'过' if r['c1']['pass'] else '不过'} | "
              f"② 残差 IC {r['c2']['mean_resid_rank_ic']} t {r['c2']['nw_t']} {'过' if r['c2']['pass'] else '不过'} | "
              f"③ 超额 {r['c3'].get('total_excess_pct')}% 换手 {r['c3'].get('mean_turnover')} "
              f"{ {True: '过', False: '不过', None: '样本不足'}[r['c3']['pass']] } → {r['verdict']}")
    if args.online_watch:
        out["watch"] = {k: ("负" if (r["c1"]["mean_rank_ic"] or 0) < 0 else "正") + f"(IC {r['c1']['mean_rank_ic']}, t {r['c1']['nw_t']})"
                        for k, r in out["results"].items()}
        print("早期预警(只看方向):", json.dumps(out["watch"], ensure_ascii=False))
    print(json.dumps(out["params"], ensure_ascii=False))
    if args.report:
        with open(args.report, "w", encoding="utf-8") as fh:
            json.dump(out, fh, ensure_ascii=False, indent=2, default=str)
    print("只读:未写库")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
