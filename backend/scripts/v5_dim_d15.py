#!/usr/bin/env python3
"""V5 各维度按当时数据重建后,当作候选因子做 D15 体检(只读;重建口径见 services/v5_dim_history.py)。

每隔 --step 个交易日取一个信号日,输出每个维度:
  IC 衰减(5/10/20/60 日 RankIC 均值 + NW t)、20 日 ICIR、逐年 IC、五档分组前瞻收益和单调性、
  对 5 个基线因子的平均相关 / 最大相关、正交后残差 IC、100 个随机因子对照(真实 IC 是随机标准差的几倍)、
  涨市 / 跌市分拆 IC、最高档换手、覆盖股票数。
--check-date:先在这一天把重建值和线上 V5 维度档位对一遍(一致率),口径差太多就别信后面的结果。

用法:
  cd backend && python scripts/v5_dim_d15.py [--start 2016-01-01] [--end …] [--step 20]
                [--dims valuation,technical,industry,fundamental,quality] [--check-date 2026-10-23] [--report x.json]
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import time
from datetime import timedelta
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import config  # noqa: E402
from services import d2_eval as de  # noqa: E402
from services import v5_dim_history as vh  # noqa: E402

HORIZONS = (5, 10, 20, 60)


def _wide(s: pd.Series) -> pd.DataFrame:
    w = s.unstack("ts_code")
    w.columns = [str(c)[:6] for c in w.columns]
    w.index = [pd.Timestamp(d).strftime("%Y-%m-%d") for d in w.index]
    return w


def build_dims(dims, dates, close, ohlcv, basic, industry, cycle, fin, roe, code_of, log=print) -> dict[str, pd.DataFrame]:
    out = {d: {} for d in dims}
    if "industry" in dims:
        out["industry"] = vh.industry_panel(close, basic["total_mv"], industry, dates)
    t0 = time.time()
    for i, d in enumerate(dates):
        if "valuation" in dims:
            out["valuation"][d] = vh.valuation_day(basic["pe_ttm"].loc[d], basic["pb"].loc[d], vh.industry_on(industry, d), cycle)
        if "technical" in dims:
            out["technical"][d] = vh.technical_day(ohlcv, d)
        if "fundamental" in dims or "quality" in dims:
            f, q = vh.fundamental_quality_day(fin, roe, code_of, vh.industry_on(industry, d), d)
            if "fundamental" in dims:
                out["fundamental"][d] = f
            if "quality" in dims:
                out["quality"][d] = q
        if (i + 1) % 10 == 0:
            log(f"  {i + 1}/{len(dates)} 个信号日,{time.time() - t0:.0f}s")
    res = {}
    for k, v in out.items():
        res[k] = v if isinstance(v, pd.DataFrame) else pd.DataFrame(v).T
        res[k] = res[k].reindex(index=dates, columns=close.columns)
    return res


def check_against_online(conn, dims, recon: dict[str, pd.Series], day: str) -> dict:
    def _tier(raw, k):
        try:
            t = (json.loads(raw) or {}).get("tiers", {}).get(k)
            return float(t) if t is not None else None
        except (TypeError, ValueError):
            return None

    d = conn.execute("SELECT MAX(calc_date) FROM comprehensive_scores WHERE calc_date <= ? AND length(v5_breakdown_json) > 5",
                     (day,)).fetchone()[0]
    rows = conn.execute("""SELECT s.code, cs.v5_breakdown_json FROM comprehensive_scores cs JOIN stocks s ON s.id=cs.stock_id
                           WHERE cs.calc_date=? AND length(cs.v5_breakdown_json) > 5""", (d,)).fetchall()
    out = {"online_date": d}
    for k in dims:
        on = pd.Series({c: _tier(raw, k) for c, raw in rows}, dtype=float).dropna()
        r = recon[k].dropna()
        both = on.index.intersection(r.index)
        if not len(both):
            out[k] = {"n": 0}
            continue
        on_t = on[both]
        out[k] = {"n": int(len(both)), "same_tier": round(float((on_t == r[both]).mean()), 3),
                  "within_1": round(float(((on_t - r[both]).abs() <= 1).mean()), 3),
                  "rank_corr": round(float(on[both].rank().corr(r[both].rank())), 3)}
    return out


def d15_report(sig: pd.DataFrame, close: pd.DataFrame, base: dict, extra: dict, step: int, lag: int, seed: int = 0,
               tiers: int | None = None) -> dict:
    """tiers=None:信号本身就是档位(V5 维度 1–5);连续因子给 tiers=5,分档和最高档换手按当天截面五分位算。"""
    tsig = sig if tiers is None else np.ceil(sig.rank(axis=1, pct=True) * tiers)
    rep: dict = {"coverage_median": int(sig.notna().sum(axis=1).median()), "signal_dates": int(sig.notna().any(axis=1).sum())}
    fwd = {h: de.forward_returns(close, h, lag).reindex(index=sig.index) for h in HORIZONS}
    ics = {}
    for h in HORIZONS:
        ic = de.rank_ic_series(sig, fwd[h])
        ics[h] = ic
        lagn = max(0, int(np.ceil(h / step)) - 1)
        rep[f"ic_{h}d"] = {"mean": round(float(ic.mean()), 4) if len(ic) else None,
                           "nw_t": round(de.nw_t(ic.values, lagn), 2) if len(ic) else None, "n": int(len(ic))}
    ic20 = ics[20]
    if len(ic20):
        rep["icir_20d"] = round(float(ic20.mean() / ic20.std()), 3) if ic20.std() > 0 else None
        rep["ic_by_year"] = {y: round(float(g.mean()), 4) for y, g in ic20.groupby(ic20.index.astype(str).str[:4])}
        rep["ic_autocorr_1"] = round(float(ic20.autocorr(1)), 3) if len(ic20) > 3 else None
        if ics[60].mean() == ics[60].mean() and ic20.mean():
            rep["decay_60_over_20"] = round(float(ics[60].mean() / ic20.mean()), 2)
    # 五档分组
    s, f = tsig.align(fwd[20], join="inner")
    grp = defaultdict_list()
    for d in s.index:
        a, b = s.loc[d], f.loc[d]
        m = a.notna() & b.notna()
        if m.sum() < 50:
            continue
        g = b[m].groupby(a[m]).mean() - b[m].mean()
        for t, v in g.items():
            grp[float(t)].append(float(v))
    tiers = sorted(grp)
    rep["tier_excess_20d_pct"] = {str(int(t)): round(float(np.mean(grp[t])) * 100, 3) for t in tiers}
    if len(tiers) >= 3:
        means = [np.mean(grp[t]) for t in tiers]
        rep["monotonicity"] = round(float(pd.Series(means).rank().corr(pd.Series(tiers).rank())), 2)
    # 和基线的相关、残差 IC
    corr = {}
    for k, v in base.items():
        cs = []
        for d in sig.index:
            if d not in v.index:
                continue
            a, b = sig.loc[d], v.loc[d]
            m = a.notna() & b.notna()
            if m.sum() >= 50:
                cs.append(a[m].rank().corr(b[m].rank()))
        corr[k] = round(float(np.nanmean(cs)), 3) if cs else None
    rep["corr_with_baselines"] = corr
    vals = [abs(v) for v in corr.values() if v is not None]
    rep["max_abs_corr"] = round(max(vals), 3) if vals else None
    res = de.residualize(sig, base, extra)
    ric = de.rank_ic_series(res, fwd[20]) if not res.empty else pd.Series(dtype=float)
    rep["resid_ic_20d"] = {"mean": round(float(ric.mean()), 4) if len(ric) else None,
                           "nw_t": round(de.nw_t(ric.values, max(0, int(np.ceil(20 / step)) - 1)), 2) if len(ric) else None}
    if len(ic20) and rep["ic_20d"]["mean"]:
        rep["resid_keep_ratio"] = round(float(ric.mean() / ic20.mean()), 2) if len(ric) else None
    # 随机因子对照(同样的遮罩)
    rng = np.random.default_rng(seed)
    rand_means = []
    for _ in range(100):
        r = pd.DataFrame(rng.standard_normal(sig.shape), index=sig.index, columns=sig.columns).where(sig.notna())
        rand_means.append(float(de.rank_ic_series(r, fwd[20]).mean()))
    sd = float(np.std(rand_means))
    rep["random_ic_sd"] = round(sd, 4)
    rep["ic_over_random_sd"] = round(float(ic20.mean()) / sd, 1) if sd > 0 and len(ic20) else None
    # 涨市 / 跌市
    mkt = fwd[20].mean(axis=1).reindex(ic20.index)
    rep["ic_up_market"] = round(float(ic20[mkt > 0].mean()), 4) if (mkt > 0).any() else None
    rep["ic_down_market"] = round(float(ic20[mkt <= 0].mean()), 4) if (mkt <= 0).any() else None
    # 最高档换手(相邻信号日)
    tops = [set(tsig.loc[d][tsig.loc[d] == tsig.loc[d].max()].index) for d in tsig.index if tsig.loc[d].notna().sum() >= 50]
    tv = [1 - len(a & b) / len(b) for a, b in zip(tops, tops[1:]) if b]
    rep["top_tier_turnover"] = round(float(np.mean(tv)), 2) if tv else None
    rep["top_tier_size_median"] = int(np.median([len(t) for t in tops])) if tops else None
    # 闸门
    m20 = rep["ic_20d"]["mean"] or 0
    rep["sanity"] = "红" if abs(m20) > 0.3 else ("黄" if abs(m20) > 0.15 else "")
    return rep


def defaultdict_list():
    from collections import defaultdict
    return defaultdict(list)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--start", default="2016-01-01")
    ap.add_argument("--end", default=None)
    ap.add_argument("--step", type=int, default=20)
    ap.add_argument("--dims", default=",".join(vh.TIER_DIMS))
    ap.add_argument("--check-date", default=None)
    ap.add_argument("--industry", default="auto", choices=("auto", "current", "pit"),
                    help="行业归属:pit = 按 ArcticDB sw_member 当天的申万二级(没记录的股票用当前分类);auto = 有表就用 pit")
    ap.add_argument("--report", default=None)
    args = ap.parse_args(argv)
    dims = [d for d in args.dims.split(",") if d in vh.TIER_DIMS]

    from services import arctic_store as st
    from services.industry_normalize import normalize_industry
    from services.valuation_engine import _is_cycle_industry

    conn = sqlite3.connect(f"file:{config.DB_PATH}?mode=ro", uri=True, timeout=30)
    srows = conn.execute("SELECT id, code, industry_sw, industry_sw2 FROM stocks").fetchall()
    code_of = {sid: code for sid, code, *_ in srows if code}
    industry = pd.Series({c: (normalize_industry(i2) or i2) if i2 else (normalize_industry(i1) or i1 or "其他")
                          for _, c, i1, i2 in srows if c})
    cycle = pd.Series({c: _is_cycle_industry(i2, i1) for _, c, i1, i2 in srows if c})
    fin = vh.load_financials(conn) if {"fundamental", "quality"} & set(dims) else {}
    roe = vh.load_roe(conn) if "fundamental" in dims else {}

    lib = st.get_library(st.LIB_CN, create=False)
    lo = pd.Timestamp(args.start) - timedelta(days=420)
    hi = pd.Timestamp(args.end) + timedelta(days=110) if args.end else None
    cols = ["open", "high", "low", "close", "volume"] if "technical" in dims else ["close"]
    px = st.read_daily(lo, hi, columns=cols, adjust="qfq", lib=lib)
    close = _wide(px["close"])
    ohlcv = {}
    if "technical" in dims:
        for code, g in px.groupby(level="ts_code"):
            g = g.droplevel("ts_code")
            g.index = [pd.Timestamp(d).strftime("%Y-%m-%d") for d in g.index]
            ohlcv[str(code)[:6]] = g[["open", "high", "low", "close", "volume"]]
    del px
    b = st.read_panel(st.BASIC, lo, hi, columns=["total_mv", "turnover_rate", "pe_ttm", "pb"], lib=lib)
    basic = {c: _wide(b[c]).reindex(index=close.index, columns=close.columns) for c in b.columns}
    del b
    tdates = list(close.index)
    industry_mode = "current"
    if args.industry != "current":
        from services import cn_reference as ref

        if lib.has_symbol(ref.SW_MEMBER):
            current = industry
            cache: dict = {}

            def industry(d, _cur=current):  # noqa: F811
                if d not in cache:
                    m = ref.sw_industry_on(d, lib=lib)
                    pit = pd.Series({str(t)[:6]: (normalize_industry(n) or n) for t, n in m["l2_name"].items() if n})
                    cache.clear()
                    cache[d] = pit.combine_first(_cur)
                return cache[d]

            industry_mode = "pit"
        elif args.industry == "pit":
            print("ArcticDB 没有 sw_member,不能按历史行业算")
            return 1
    print(f"行业归属:{'当天申万二级(sw_member)' if industry_mode == 'pit' else '当前分类(已知偏差)'}")
    last_ok = tdates[-61] if len(tdates) > 61 else tdates[-1]  # 留出 60 日前瞻
    end = min(args.end or last_ok, last_ok)
    window = [d for d in tdates if args.start <= d <= end]
    dates = window[::args.step]
    print(f"信号日 {len(dates)} 个:{dates[0]} ~ {dates[-1]},维度 {dims}")

    out: dict = {"params": {"start": dates[0], "end": dates[-1], "step": args.step, "signal_dates": len(dates),
                            "entry_lag": int(getattr(config, "IC_ENTRY_LAG", 1) or 0), "dims": dims,
                            "industry_mode": industry_mode}}
    if args.check_date:
        cd = max(d for d in tdates if d <= args.check_date)
        one = build_dims(dims, [cd], close, ohlcv, basic, industry, cycle, fin, roe, code_of, log=lambda *_: None)
        out["check_vs_online"] = check_against_online(conn, dims, {k: v.loc[cd] for k, v in one.items()}, cd)
        print("和线上对照:", json.dumps(out["check_vs_online"], ensure_ascii=False))
    conn.close()

    panels = build_dims(dims, dates, close, ohlcv, basic, industry, cycle, fin, roe, code_of)
    base, extra = de.baseline_factors(close, basic, industry, dates)
    lag = out["params"]["entry_lag"]
    out["results"] = {}
    for k in dims:
        r = d15_report(panels[k], close, base, extra, args.step, lag)
        out["results"][k] = r
        print(f"[{k}] 覆盖 {r['coverage_median']} 只 | 20日 IC {r['ic_20d']['mean']} t {r['ic_20d']['nw_t']} "
              f"ICIR {r.get('icir_20d')} | 随机 {r.get('ic_over_random_sd')}σ | 残差 {r['resid_ic_20d']['mean']} "
              f"t {r['resid_ic_20d']['nw_t']} | 最大基线相关 {r['max_abs_corr']} | 单调 {r.get('monotonicity')} "
              f"| 逐年 {r.get('ic_by_year')}")
    if args.report:
        with open(args.report, "w", encoding="utf-8") as fh:
            json.dump(out, fh, ensure_ascii=False, indent=2, default=str)
    print("只读:未写库")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
