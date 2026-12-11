#!/usr/bin/env python3
"""D29.3 财报质量因子研究(只读,不写库):用 ArcticDB 时点财报(fin_income / fin_cashflow / fin_balancesheet)
算 5 个质量指标 + 等权合成,每个都做 D15 体检(口径同 scripts/v5_dim_d15.py 的 d15_report)。

指标(方向统一成"越大越好"):
  accruals       −(净利润 − 经营现金流) / 平均总资产 × 年化(Sloan 1996,应计越低越好)
  cash_conv      经营现金流 / 净利润(净利润 > 0 才算,截到 [−5, 5])
  ar_gap         −(应收账款 + 应收票据同比 − 营收同比)(应收涨得比收入快是红旗)
  inv_gap        −(存货同比 − 营业成本同比)(存货涨得比成本快是红旗)
  rd_cap         −研发资本化率 = −开发支出同比增加 / (费用化研发 + 开发支出增加)(有研发的才算)
  quality_eq     上面 5 个当天截面 z 分数的平均(至少 3 个有值)

时点:每个信号日只用 known_date(公告日,更正取更正日)≤ 当天的版本;同一报告期取最新版本;每只股票取最新报告期,
报告期超过 400 天没更新的不算。利润表、现金流量表是年初累计数,同比用上年同期,年化按报告期月数。
排除金融(comp_type 2 银行 / 3 保险 / 4 证券)。只用合并报表(report_type 1、4)。

用法:
  cd backend && python scripts/quality_factor_study.py [--start 2016-01-01] [--end …] [--step 20]
                [--fin-uri lmdb://…](财报所在库,默认 config.ARCTIC_URI) [--report x.json]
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

import config  # noqa: E402
from services import arctic_store as st  # noqa: E402
from services import cn_fundamentals as cf  # noqa: E402
from services import d2_eval as de  # noqa: E402

FIELDS = {
    "income": ["n_income", "revenue", "oper_cost", "rd_exp"],
    "cashflow": ["n_cashflow_act"],
    "balancesheet": ["total_assets", "accounts_receiv", "notes_receiv", "inventories", "r_and_d"],
}
METRICS = ("accruals", "cash_conv", "ar_gap", "inv_gap", "rd_cap")
FINANCIAL_COMP = {"2", "3", "4"}
STALE_DAYS = 400


def load_versions(lib, fields_by_stmt: dict | None = None) -> pd.DataFrame:
    """几张表全部版本,按 (ts_code, end_date, known_date) 合并成一张宽表;只留合并报表。
    fields_by_stmt 默认 FIELDS;利润表必须在里面(comp_type 从利润表取)。"""
    frames = []
    for stmt, fields in (fields_by_stmt or FIELDS).items():
        sym = cf.symbol_for(stmt)
        cols = ["end_date", "report_type", "comp_type", "update_flag", *fields]
        df = lib.read(sym, columns=cols).data.reset_index()
        df = df[df["report_type"].astype(str).isin(cf.DEFAULT_REPORT_TYPES)]
        df = df.sort_values(["ts_code", "end_date", "known_date", "update_flag", "report_type"], kind="mergesort")
        df = df.drop_duplicates(["ts_code", "end_date", "known_date"], keep="last")
        keep = ["ts_code", "end_date", "known_date", *fields] + (["comp_type"] if stmt == "income" else [])
        frames.append(df[keep].set_index(["ts_code", "end_date", "known_date"]))
    v = pd.concat(frames, axis=1).sort_index()
    # 三张表公告日可能不同:同一报告期内按公告日向前填(后公告的表补上先公告的值)
    v = v.groupby(level=["ts_code", "end_date"]).ffill()
    return v.reset_index()


def pit_snapshot(v: pd.DataFrame, day: pd.Timestamp) -> pd.DataFrame:
    """截至 day 已公告:每个 (股票, 报告期) 的最新版本。索引 (ts_code, end_date)。"""
    s = v[v["known_date"] <= day]
    return s.groupby(["ts_code", "end_date"], sort=False).tail(1).set_index(["ts_code", "end_date"])


def _yoy(cur: pd.Series, prev: pd.Series) -> pd.Series:
    return (cur / prev.where(prev > 0) - 1).where(cur.notna())


def metrics_on(snap: pd.DataFrame, day: pd.Timestamp) -> pd.DataFrame:
    """一个时点快照 → 每只股票的 5 个指标(索引 6 位代码)。"""
    if snap.empty:
        return pd.DataFrame(columns=METRICS)
    latest_end = snap.reset_index().groupby("ts_code")["end_date"].max()
    latest_end = latest_end[latest_end >= day - pd.Timedelta(days=STALE_DAYS)]
    ends = pd.DatetimeIndex(latest_end.values)
    idx = pd.MultiIndex.from_arrays([latest_end.index, ends], names=["ts_code", "end_date"])
    cur = snap.reindex(idx)
    prev_idx = pd.MultiIndex.from_arrays([latest_end.index, ends - pd.DateOffset(years=1)], names=idx.names)
    prev = snap.reindex(prev_idx)
    prev.index = idx
    ye_idx = pd.MultiIndex.from_arrays([latest_end.index, pd.to_datetime([f"{d.year - 1}-12-31" for d in ends])],
                                       names=idx.names)
    ye = snap.reindex(ye_idx)
    ye.index = idx

    months = pd.Series(ends.month, index=idx).astype(float)
    ann = 12.0 / months
    avg_ta = pd.concat([cur["total_assets"], ye["total_assets"]], axis=1).mean(axis=1)
    ni, ocf = cur["n_income"], cur["n_cashflow_act"]
    out = pd.DataFrame(index=idx)
    out["accruals"] = -((ni - ocf) / avg_ta.where(avg_ta > 0) * ann)
    out["cash_conv"] = (ocf / ni.where(ni > 0)).clip(-5, 5)
    ar = cur["accounts_receiv"].fillna(0) + cur["notes_receiv"].fillna(0)
    ar_p = prev["accounts_receiv"].fillna(0) + prev["notes_receiv"].fillna(0)
    ar_has = cur["accounts_receiv"].notna() & prev["accounts_receiv"].notna()
    out["ar_gap"] = -(_yoy(ar, ar_p) - _yoy(cur["revenue"], prev["revenue"])).where(ar_has).clip(-5, 5)
    out["inv_gap"] = -(_yoy(cur["inventories"], prev["inventories"]) - _yoy(cur["oper_cost"], prev["oper_cost"])).clip(-5, 5)
    d_dev = cur["r_and_d"].fillna(0) - prev["r_and_d"].fillna(0)
    rd = cur["rd_exp"]
    denom = rd + d_dev.clip(lower=0)
    out["rd_cap"] = -(d_dev.clip(lower=0) / denom.where(denom > 0)).where(rd > 0)
    comp = cur["comp_type"].astype(str)
    out = out[~comp.isin(FINANCIAL_COMP).values]
    out.index = [str(t)[:6] for t in out.index.get_level_values("ts_code")]
    out = out[~out.index.duplicated(keep="last")]   # 同一 6 位代码两个后缀(如迁板)只留一个
    return out.replace([np.inf, -np.inf], np.nan)


def zscore_row(s: pd.Series) -> pd.Series:
    sd = s.std()
    return (s - s.mean()) / sd if sd and sd > 0 else s * np.nan


def main(argv=None) -> int:
    from v5_dim_d15 import _wide, d15_report

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--start", default="2016-01-01")
    ap.add_argument("--end", default=None)
    ap.add_argument("--step", type=int, default=20)
    ap.add_argument("--fin-uri", default=None, help="财报所在 ArcticDB(默认 config.ARCTIC_URI)")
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

    lo = pd.Timestamp(args.start) - timedelta(days=420)
    hi = pd.Timestamp(args.end) + timedelta(days=110) if args.end else None
    close = _wide(st.read_daily(lo, hi, columns=["close"], adjust="qfq", lib=lib)["close"])
    b = st.read_panel(st.BASIC, lo, hi, columns=["total_mv", "turnover_rate", "pe_ttm", "pb"], lib=lib)
    basic = {c: _wide(b[c]).reindex(index=close.index, columns=close.columns) for c in b.columns}
    del b
    from db_util import connect_db
    from services.industry_normalize import normalize_industry

    conn = connect_db(ro=True)
    srows = conn.execute("SELECT code, industry_sw, industry_sw2 FROM stocks").fetchall()
    conn.close()
    industry = pd.Series({c: (normalize_industry(i2) or i2) if i2 else (normalize_industry(i1) or i1 or "其他")
                          for c, i1, i2 in srows if c})

    tdates = list(close.index)
    last_ok = tdates[-61] if len(tdates) > 61 else tdates[-1]
    end = min(args.end or last_ok, last_ok)
    dates = [d for d in tdates if args.start <= d <= end][::args.step]
    print(f"信号日 {len(dates)} 个:{dates[0]} ~ {dates[-1]}(行情 {time.time() - t0:.0f}s)", flush=True)

    rows = {m: {} for m in METRICS}
    for d in dates:
        day = pd.Timestamp(d)
        m = metrics_on(pit_snapshot(v, day), day)
        for k in METRICS:
            rows[k][d] = m[k]
    panels = {k: pd.DataFrame(rows[k]).T.reindex(index=dates).reindex(columns=close.columns) for k in METRICS}
    z = [p.apply(zscore_row, axis=1) for p in panels.values()]
    cnt = sum(x.notna().astype(int) for x in z)
    panels["quality_eq"] = (sum(x.fillna(0) for x in z) / cnt.where(cnt >= 3))
    print(f"指标算完({time.time() - t0:.0f}s)", flush=True)

    base, extra = de.baseline_factors(close, basic, industry, dates)
    lag = int(getattr(config, "IC_ENTRY_LAG", 1) or 0)
    out: dict = {"params": {"start": dates[0], "end": dates[-1], "step": args.step, "signal_dates": len(dates),
                            "entry_lag": lag, "fin_uri": "custom" if args.fin_uri else "default",
                            "industry_for_baseline": "当前分类"}, "results": {}}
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
