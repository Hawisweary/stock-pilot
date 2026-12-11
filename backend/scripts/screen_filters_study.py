#!/usr/bin/env python3
"""D29.3 / D29.4 跟进研究(只读,不写库):在现有选股基础上加两种过滤,看能不能少亏、多赚。

  1. 财报红旗排除:去掉 D29.3 等权质量合成分最差的 10% / 20% / 30%(当天截面)
  2. 成长性过滤(林奇 PEG 的条件):归母净利 3 年年化增速 10%–50%、资产负债率 < 60%
基础组合:股票池全市场等权、V5 估值维度最高档(前 20%)等权。调仓每 20 / 60 个交易日。
每个变体和对应的基础组合比:年化、夏普、最大回撤,以及"变体 − 基础"日收益差的年化和 Newey-West t(滞后 20)。
口径同 scripts/master_rules_study.py(股票池、成交时点、成本)和 scripts/quality_factor_study.py(质量合成)。

用法:
  cd backend && python scripts/screen_filters_study.py [--start 2016-01-01] [--fin-uri lmdb://…] [--report x.json]
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import timedelta
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from services import arctic_store as st  # noqa: E402
from services import cn_fundamentals as cf  # noqa: E402

FREQS = (20, 60)
DROPS = (0.1, 0.2, 0.3)


def nw_mean_t(x: np.ndarray, lag: int = 20) -> float:
    x = x[np.isfinite(x)]
    n = len(x)
    if n < 50:
        return float("nan")
    u = x - x.mean()
    s = u @ u / n
    for k in range(1, lag + 1):
        s += 2 * (1 - k / (lag + 1)) * (u[k:] @ u[:-k]) / n
    return float(x.mean() / np.sqrt(s / n)) if s > 0 else float("nan")


def drop_worst(member: pd.DataFrame, quality: pd.DataFrame, frac: float) -> pd.DataFrame:
    """member:信号日 × 代码(1 = 在组合候选里,NaN = 不在)。去掉当天质量分最差 frac 的(在全股票池里排)。
    没有质量分的股票保留(不因为缺数据被排除)。"""
    cut = quality.quantile(frac, axis=1)
    bad = quality.lt(cut, axis=0)
    return member.where(~bad.reindex_like(member).fillna(False))


def compare(var: pd.Series, base: pd.Series) -> dict:
    d = (var - base).dropna()
    return {"diff_ann_pct": round(float(d.mean() * 244 * 100), 2), "diff_nw_t": round(nw_mean_t(d.values), 2)}


def main(argv=None) -> int:
    from master_rules_study import FIELDS as MR_FIELDS, fundamentals_on, load_namechange, perf, simulate, st_codes_on, \
        FINANCIAL_COMP
    from quality_factor_study import FIELDS as Q_FIELDS, METRICS, load_versions, metrics_on, pit_snapshot, zscore_row
    from services import v5_dim_history as vh
    from services.industry_normalize import normalize_industry
    from services.valuation_engine import _is_cycle_industry
    from db_util import connect_db
    from v5_dim_d15 import _wide

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--start", default="2016-01-01")
    ap.add_argument("--end", default=None)
    ap.add_argument("--fin-uri", default=None)
    ap.add_argument("--namechange-dir", default=str(Path(__file__).resolve().parents[2] / "data/staging/tushare/namechange"))
    ap.add_argument("--report", default=None)
    args = ap.parse_args(argv)
    t0 = time.time()

    lib = st.get_library(st.LIB_CN, create=False)
    fin_lib = st.get_library(st.LIB_CN, uri=args.fin_uri, create=False) if args.fin_uri else lib
    if not fin_lib.has_symbol(cf.symbol_for("income")):
        print("没有 fin_income;用 --fin-uri 指到有财报的库")
        return 1
    fields = {k: sorted(set(MR_FIELDS.get(k, [])) | set(Q_FIELDS.get(k, []))) for k in set(MR_FIELDS) | set(Q_FIELDS)}
    v = load_versions(fin_lib, {"income": fields.pop("income"), **fields})
    nc = load_namechange(args.namechange_dir)
    lo = pd.Timestamp(args.start) - timedelta(days=800)
    hi = pd.Timestamp(args.end) + timedelta(days=200) if args.end else None
    close = _wide(st.read_daily(lo, hi, columns=["close"], adjust="qfq", lib=lib)["close"])
    b = st.read_panel(st.BASIC, lo, hi, columns=["total_mv", "pe_ttm", "pb"], lib=lib)
    basic = {c: _wide(b[c]).reindex(index=close.index, columns=close.columns) for c in b.columns}
    del b
    conn = connect_db(ro=True)
    srows = conn.execute("SELECT code, industry_sw, industry_sw2 FROM stocks").fetchall()
    conn.close()
    industry = pd.Series({c: (normalize_industry(i2) or i2) if i2 else (normalize_industry(i1) or i1 or "其他")
                          for c, i1, i2 in srows if c})
    cycle = pd.Series({c: _is_cycle_industry(i2, i1) for c, i1, i2 in srows if c})
    tdates = list(close.index)
    end = min(args.end or tdates[-61], tdates[-61])
    dates = [d for d in tdates if args.start <= d <= end][::20]
    print(f"信号日 {len(dates)} 个:{dates[0]} ~ {dates[-1]}(读数 {time.time() - t0:.0f}s)", flush=True)

    uni, val, qual, growth = {}, {}, {}, {}
    for d in dates:
        day = pd.Timestamp(d)
        snap = pit_snapshot(v, day)
        f = fundamentals_on(snap, day)
        f = f[~f["comp_type"].isin(FINANCIAL_COMP)]
        mv = basic["total_mv"].loc[d].dropna()
        mv = mv[mv >= mv.quantile(0.20)]
        sts = st_codes_on(nc, day)
        codes = [c for c in f.index if c in mv.index and c not in sts]
        uni[d] = pd.Series(1.0, index=codes)
        val[d] = vh.valuation_day(basic["pe_ttm"].loc[d], basic["pb"].loc[d], industry, cycle).reindex(codes)
        m = metrics_on(snap, day).reindex(codes)
        z = m[list(METRICS)].apply(zscore_row)
        cnt = z.notna().sum(axis=1)
        qual[d] = z.mean(axis=1).where(cnt >= 3)
        ff = f.loc[codes]
        n0, n3 = ff["ni_y0"], ff["ni_y3"]
        g = (n0 / n3.where(n3 > 0)).where(n0 > 0) ** (1 / 3) - 1
        dta = ff["total_liab"] / ff["total_assets"].where(ff["total_assets"] > 0)
        growth[d] = ((g >= 0.10) & (g <= 0.50) & (dta < 0.60)).astype(float)
    P = lambda x: pd.DataFrame(x).T.reindex(index=dates, columns=close.columns)  # noqa: E731
    uni, val, qual, growth = P(uni), P(val), P(qual), P(growth)
    val_top = uni.where(val.ge(val.quantile(0.8, axis=1), axis=0))
    print(f"信号算完({time.time() - t0:.0f}s);估值最高档中位 {int(val_top.notna().sum(axis=1).median())} 只", flush=True)

    sim_close = close.loc[dates[0]:]
    sim_ret = sim_close.pct_change(fill_method=None).fillna(0.0)
    big = 10 ** 6
    out: dict = {"params": {"start": dates[0], "end": dates[-1], "freqs": FREQS, "drops": DROPS,
                            "growth_filter": "3 年归母净利年化 10%–50% 且资产负债率 < 60%",
                            "note": "全 A 去金融 / ST / 市值最小 20%;下一交易日收盘成交;单边 0.13% + 印花税"}, "results": {}}
    for base_name, base_mem in (("股票池等权", uni), ("V5 估值最高档", val_top)):
        for fq in FREQS:
            base_r = simulate(base_mem, sim_close, big, fq, sim_ret)
            rows = {"基础": {**perf(base_r), "size_median": int(base_mem.notna().sum(axis=1).median())}}
            variants = {f"去质量最差 {int(x * 100)}%": drop_worst(base_mem, qual, x) for x in DROPS}
            variants["成长过滤"] = base_mem.where(growth.reindex_like(base_mem) > 0)
            variants["去质量最差 20% + 成长过滤"] = drop_worst(base_mem, qual, 0.2).where(growth.reindex_like(base_mem) > 0)
            for name, mem in variants.items():
                r = simulate(mem, sim_close, big, fq, sim_ret)
                rows[name] = {**perf(r), **compare(r, base_r), "size_median": int(mem.notna().sum(axis=1).median())}
            key = f"{base_name} · 每{fq}日"
            out["results"][key] = rows
            print(f"\n[{key}]", flush=True)
            for name, x in rows.items():
                print(f"  {name:<18} 年化 {x.get('ann_pct')}% 夏普 {x.get('sharpe')} 回撤 {x.get('max_dd_pct')}% "
                      f"持股中位 {x.get('size_median')} | 比基础 {x.get('diff_ann_pct', '')}%/年 t {x.get('diff_nw_t', '')}",
                      flush=True)
    out["seconds"] = round(time.time() - t0)
    if args.report:
        with open(args.report, "w", encoding="utf-8") as fh:
            json.dump(out, fh, ensure_ascii=False, indent=2, default=str)
        print("报告:", args.report)
    print("只读:未写库")
    return 0


if __name__ == "__main__":
    sys.exit(main())
