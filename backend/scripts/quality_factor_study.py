#!/usr/bin/env python3
"""D29.3 财报质量因子研究(只读,不写库):用 ArcticDB 时点财报(fin_income / fin_cashflow / fin_balancesheet)
算 5 个质量指标 + 等权合成,每个都做 D15 体检(口径同 scripts/v5_dim_d15.py 的 d15_report)。

指标(方向统一成"越大越好"):
  accruals       −(净利润 − 经营现金流) / 平均总资产 × 年化(Sloan 1996,应计越低越好)
  cash_conv      经营现金流 / 净利润(净利润 > 0 才算,截到 [−5, 5])
  ar_gap         −(应收账款 + 应收票据同比 − 营收同比)(应收涨得比收入快是红旗)
  inv_gap        −(存货同比 − 营业成本同比)(存货涨得比成本快是红旗)
  rd_cap         −研发资本化率 = −开发支出同比增加 / (费用化研发 + 开发支出增加)(有研发的才算)
  quality_eq     上面 5 个清洗后(去极值 → z 分数)的平均(至少 3 个有值)
  quality_eq_n   同上,每个指标再去掉行业(申万一级,当天的)和市值的影响

股票池:统一股票池(services/research_clean.py,决策 7)。12/24 以前没有股票池,z 分数也没去极值。

时点:每个信号日只用 known_date(公告日,更正取更正日)≤ 当天的版本;同一报告期取最新版本;每只股票取最新报告期,
报告期超过 400 天没更新的不算。利润表、现金流量表是年初累计数,同比用上年同期,年化按报告期月数。
排除金融(comp_type 2 银行 / 3 保险 / 4 证券)。只用合并报表(report_type 1、4)。

用法:
  cd backend && python scripts/quality_factor_study.py [--start 2016-01-01] [--end …] [--step 20]
                [--fin-uri lmdb://…](财报所在库,默认 config.ARCTIC_URI) [--staging DIR] [--report x.json]
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import config  # noqa: E402
from services import arctic_store as st  # noqa: E402
from services import cn_fundamentals as cf  # noqa: E402
from services import d2_eval as de  # noqa: E402
from services import fin_factors as ff  # noqa: E402
from services.quality_factor import FIELDS, METRICS, combine, metrics_on, pit_snapshot  # noqa: E402

def load_versions(lib, fields_by_stmt: dict | None = None) -> pd.DataFrame:
    return ff.load_versions(lib, fields=fields_by_stmt or FIELDS)


def composite(panels: dict[str, pd.DataFrame], s, neutral: bool = False) -> pd.DataFrame:
    """5 个指标各自清洗(股票池 → 去极值 → z 分数)后取平均,至少 3 个有值。"""
    return combine([s.clean(panels[m], neutral=neutral) for m in METRICS])


def metric_panels(v: pd.DataFrame, s) -> dict[str, pd.DataFrame]:
    rows = {m: {} for m in METRICS}
    for d in s.dates:
        day = pd.Timestamp(d)
        m = metrics_on(pit_snapshot(v, day), day)
        for k in METRICS:
            rows[k][d] = m[k]
    return {k: pd.DataFrame(rows[k]).T.reindex(index=s.dates, columns=s.close.columns) for k in METRICS}


def main(argv=None) -> int:
    from services.study_inputs import load
    from v5_dim_d15 import d15_report

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--start", default="2016-01-01")
    ap.add_argument("--end", default=None)
    ap.add_argument("--step", type=int, default=20)
    ap.add_argument("--fin-uri", default=None, help="财报所在 ArcticDB(默认 config.ARCTIC_URI)")
    ap.add_argument("--staging", default=None, help="库里没有历史名称 / 历史行业时(开发机)从这个 Tushare 下载目录读")
    ap.add_argument("--report", default=None)
    args = ap.parse_args(argv)
    t0 = time.time()

    lib = st.get_library(st.LIB_CN, create=False)
    fin_lib = st.get_library(st.LIB_CN, uri=args.fin_uri, create=False) if args.fin_uri else lib
    if not fin_lib.has_symbol(cf.symbol_for("income")):
        print("ArcticDB 没有 fin_income(财报还没导入);用 --fin-uri 指到有财报的库")
        return 1
    v = load_versions(fin_lib)
    print(f"财报版本 {len(v)} 行,{v['ts_code'].nunique()} 只({time.time() - t0:.0f}s)", flush=True)

    s = load(args.start, args.end, step=args.step, basic=("total_mv", "turnover_rate", "pe_ttm", "pb"), staging=args.staging, lib=lib)
    close, basic, industry, dates = s.close, s.basic, s.industry, s.dates
    print(f"信号日 {len(dates)} 个:{dates[0]} ~ {dates[-1]}(行情 {time.time() - t0:.0f}s)", flush=True)

    raw = metric_panels(v, s)
    panels = {k: x.where(s.pool.mask) for k, x in raw.items()}
    panels["quality_eq"], panels["quality_eq_n"] = composite(raw, s), composite(raw, s, neutral=True)
    print(f"指标算完({time.time() - t0:.0f}s)", flush=True)

    base, extra = de.baseline_factors(close, basic, industry, dates)
    lag = int(getattr(config, "IC_ENTRY_LAG", 1) or 0)
    out: dict = {"params": {"start": dates[0], "end": dates[-1], "step": args.step, "signal_dates": len(dates),
                            "entry_lag": lag, "fin_uri": "custom" if args.fin_uri else "default",
                            **s.meta}, "results": {}}
    for k, p in panels.items():
        r = d15_report(p, close, base, extra, args.step, lag, tiers=5)
        out["results"][k] = r
        print(f"[{k}] 覆盖 {r['coverage_median']} 只 | 20日 IC {r['ic_20d']['mean']} t {r['ic_20d']['nw_t']} "
              f"ICIR {r.get('icir_20d')} | 随机 {r.get('ic_over_random_sd')}σ | 残差 {r['resid_ic_20d']['mean']} "
              f"t {r['resid_ic_20d']['nw_t']} | 最大基线相关 {r['max_abs_corr']} | 单调 {r.get('monotonicity')} "
              f"| 五档超额 {r.get('tier_excess_20d_pct')} | 逐年 {r.get('ic_by_year')}", flush=True)
    out["seconds"] = round(time.time() - t0)
    if args.report:
        with open(args.report, "w", encoding="utf-8") as fh:
            json.dump(out, fh, ensure_ascii=False, indent=2, default=str)
        print("报告:", args.report)
    print("只读:未写库")
    return 0


if __name__ == "__main__":
    sys.exit(main())
