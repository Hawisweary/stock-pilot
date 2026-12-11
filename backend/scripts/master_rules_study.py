#!/usr/bin/env python3
"""D29.4 大师规则选股研究(只读,不写库):格林布拉特神奇公式、格雷厄姆防御型、林奇 PEG。
每个信号先过 D15 体检,再做扣成本的 Top N 等权组合模拟,对照全市场等权和 V5 估值维度最高档,
参数(N × 调仓间隔)用 D29.1 过拟合统计看稳不稳。

公式(时点财报:每个信号日只用已公告版本;利润表累计数换成 TTM):
  神奇公式   EBIT_TTM / (经营性营运资本 + 固定资产) 和 EBIT_TTM / 企业价值 两项截面分位相加
             EBIT 用利润总额 + 财务费用;经营性营运资本 = (流动资产 − 货币资金) − (流动负债 − 短期借款 − 一年内到期非流动负债),
             小于 0 记 0;企业价值 = 总市值 + 有息负债 − 货币资金
  格雷厄姆   7 条通过几条(0–7):总市值在当天前 70%、流动比率 > 2、非流动负债 < 营运资本、近 5 个年报归母净利都 > 0、
             股息率(TTM)当天和 1 年、2 年前都 > 0、近 3 年归母净利均值 ≥ 再往前 3 年均值 × 1.33、
             (PE ≤ 15 且 PB ≤ 1.5)或 PE × PB ≤ 22.5
             (原版 10 年数据、20 年分红;按 A 股和 2015 年起的财报长度缩成 6 年窗口;用归母净利不用 EPS,避开股本变动)
  林奇 PEG   PE_TTM / (近 3 年归母净利年化增速 × 100),只看增速 10%–50%、资产负债率 < 60%、PE > 0;越低越好
股票池:排除银行 / 保险 / 证券、当天是 ST 的(namechange 历史)、总市值最小 20%。不限历史成分(全 A)。
组合:信号日收盘定仓,下一交易日收盘成交;等权;单边成本 0.13%(佣金 + 滑点),卖出另加印花税(2023-08-28 前 0.1%,之后 0.05%)。

用法:
  cd backend && python scripts/master_rules_study.py [--start 2016-01-01] [--end …] [--fin-uri lmdb://…]
                [--namechange-dir ../data/staging/tushare/namechange] [--report x.json]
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
from services import overfit_stats as ofs  # noqa: E402

FIELDS = {
    "income": ["total_profit", "fin_exp", "n_income_attr_p"],
    "balancesheet": ["total_cur_assets", "total_cur_liab", "money_cap", "st_borr", "lt_borr", "bond_payable",
                     "non_cur_liab_due_1y", "fix_assets", "total_ncl", "total_liab", "total_assets"],
}
FLOW = ("total_profit", "fin_exp", "n_income_attr_p")
FINANCIAL_COMP = {"2", "3", "4"}
STALE_DAYS = 400
STEP = 20                      # 信号日间隔(交易日);调仓间隔取它的倍数
N_LIST = (10, 20, 30, 50)
FREQ_LIST = (60, 120)          # 季度、半年
BUY_COST, SELL_COST = 0.0013, 0.0013
STAMP_CHANGE = "2023-08-28"


def _z(s: pd.Series) -> pd.Series:
    return s.fillna(0)


def fundamentals_on(snap: pd.DataFrame, day: pd.Timestamp) -> pd.DataFrame:
    """时点快照(索引 ts_code, end_date)→ 每只股票最新报告期的 TTM / 资产负债表数 + 年报归母净利历史。索引 ts_code。"""
    if snap.empty:
        return pd.DataFrame()
    r = snap.reset_index()
    latest = r.groupby("ts_code")["end_date"].max()
    latest = latest[latest >= day - pd.Timedelta(days=STALE_DAYS)]
    ends = pd.DatetimeIndex(latest.values)
    codes = latest.index
    idx = pd.MultiIndex.from_arrays([codes, ends], names=["ts_code", "end_date"])
    cur = snap.reindex(idx)

    def at(dates):
        x = snap.reindex(pd.MultiIndex.from_arrays([codes, pd.DatetimeIndex(dates)], names=idx.names))
        x.index = codes
        return x

    prev_same = at(ends - pd.DateOffset(years=1))
    prev_ye = at(pd.to_datetime([f"{d.year - 1}-12-31" for d in ends]))
    cur.index = codes
    out = pd.DataFrame(index=codes)
    is_annual = pd.Series(ends.month == 12, index=codes)
    for f in FLOW:
        ttm = cur[f] + prev_ye[f] - prev_same[f]
        out[f + "_ttm"] = cur[f].where(is_annual, ttm)
    for f in FIELDS["balancesheet"]:
        out[f] = cur[f]
    out["comp_type"] = cur["comp_type"].astype(str)
    # 年报归母净利:最近一个已公告年报往前 6 年
    last_annual_year = pd.Series([d.year if d.month == 12 else d.year - 1 for d in ends], index=codes)
    for k in range(6):
        yrs = pd.to_datetime([f"{y - k}-12-31" for y in last_annual_year.values])
        out[f"ni_y{k}"] = at(yrs)["n_income_attr_p"].values
    out.index = [str(t)[:6] for t in out.index]
    return out[~out.index.duplicated(keep="last")]


def magic_formula(f: pd.DataFrame, mv_yuan: pd.Series) -> pd.DataFrame:
    ebit = f["total_profit_ttm"] + _z(f["fin_exp_ttm"])
    nwc = (f["total_cur_assets"] - _z(f["money_cap"])) - (f["total_cur_liab"] - _z(f["st_borr"]) - _z(f["non_cur_liab_due_1y"]))
    cap = nwc.clip(lower=0) + _z(f["fix_assets"])
    debt = _z(f["st_borr"]) + _z(f["lt_borr"]) + _z(f["bond_payable"]) + _z(f["non_cur_liab_due_1y"])
    ev = mv_yuan.reindex(f.index) + debt - _z(f["money_cap"])
    roc = (ebit / cap.where(cap > 0))
    ey = (ebit / ev.where(ev > 0))
    score = roc.rank(pct=True) + ey.rank(pct=True)
    return pd.DataFrame({"roc": roc, "ey": ey, "score": score.where(roc.notna() & ey.notna())})


def graham_count(f: pd.DataFrame, mv: pd.Series, pe: pd.Series, pb: pd.Series, dv_now: pd.Series,
                 dv_1y: pd.Series, dv_2y: pd.Series) -> pd.DataFrame:
    i = f.index
    mv, pe, pb = mv.reindex(i), pe.reindex(i), pb.reindex(i)
    nwc = f["total_cur_assets"] - f["total_cur_liab"]
    ni = f[[f"ni_y{k}" for k in range(6)]]
    c = pd.DataFrame(index=i)
    c["size"] = mv >= mv.quantile(0.30)
    c["current_ratio"] = (f["total_cur_assets"] / f["total_cur_liab"].where(f["total_cur_liab"] > 0)) > 2
    c["ltd_lt_nwc"] = _z(f["total_ncl"]) < nwc
    c["profit_5y"] = (ni.iloc[:, :5] > 0).all(axis=1) & ni.iloc[:, :5].notna().all(axis=1)
    c["dividend"] = (dv_now.reindex(i) > 0) & (dv_1y.reindex(i) > 0) & (dv_2y.reindex(i) > 0)
    recent, early = ni.iloc[:, :3].mean(axis=1), ni.iloc[:, 3:6].mean(axis=1)
    c["growth"] = (early > 0) & (recent >= early * 1.33) & ni.notna().all(axis=1)
    c["valuation"] = (pe > 0) & (((pe <= 15) & (pb <= 1.5)) | (pe * pb <= 22.5))
    c["count"] = c.sum(axis=1).astype(float)
    return c


def lynch_peg(f: pd.DataFrame, pe: pd.Series) -> pd.Series:
    i = f.index
    pe = pe.reindex(i)
    n0, n3 = f["ni_y0"], f["ni_y3"]
    g = (n0 / n3.where(n3 > 0)).where(n0 > 0) ** (1 / 3) - 1
    dta = f["total_liab"] / f["total_assets"].where(f["total_assets"] > 0)
    ok = (g >= 0.10) & (g <= 0.50) & (dta < 0.60) & (pe > 0)
    peg = pe / (g * 100)
    return (-peg).where(ok)


def st_codes_on(nc: pd.DataFrame, day: pd.Timestamp) -> set:
    m = (nc["start"] <= day) & ((nc["end"].isna()) | (nc["end"] >= day)) & nc["is_st"]
    return set(nc.loc[m, "code"])


def load_namechange(d: str) -> pd.DataFrame:
    files = sorted(Path(d).glob("*.parquet"))
    if not files:
        return pd.DataFrame(columns=["code", "start", "end", "is_st"])
    x = pd.concat([pd.read_parquet(f) for f in files], ignore_index=True).drop_duplicates()
    return pd.DataFrame({"code": x["ts_code"].astype(str).str[:6],
                         "start": pd.to_datetime(x["start_date"], errors="coerce"),
                         "end": pd.to_datetime(x["end_date"], errors="coerce"),
                         "is_st": x["name"].astype(str).str.upper().str.contains("ST")})


def simulate(scores: pd.DataFrame, close: pd.DataFrame, n: int, every: int, ret: pd.DataFrame | None = None) -> pd.Series:
    """scores:信号日 × 代码(越大越好,NaN = 不可选)。每 every / STEP 个信号日调仓,取前 n 等权。返回扣成本日收益。"""
    k = max(1, every // STEP)
    rb = list(scores.index[::k])
    if ret is None:
        ret = close.pct_change(fill_method=None).fillna(0.0)
    days = list(close.index)
    pos = {d: i for i, d in enumerate(days)}
    W = pd.DataFrame(0.0, index=close.index, columns=close.columns)
    cost = pd.Series(0.0, index=close.index)
    prev = pd.Series(0.0, index=close.columns)
    marks = []
    for d in rb:
        s = scores.loc[d].dropna()
        pick = s.nlargest(n).index if len(s) >= n else s.index
        w = pd.Series(0.0, index=close.columns)
        if len(pick):
            w[pick] = 1.0 / len(pick)
        i = pos.get(d)
        if i is None or i + 1 >= len(days):
            continue
        trade_day = days[i + 1]
        stamp = 0.001 if trade_day < STAMP_CHANGE else 0.0005
        diff = w - prev
        cost[trade_day] += diff.clip(lower=0).sum() * BUY_COST + (-diff.clip(upper=0)).sum() * (SELL_COST + stamp)
        marks.append((i + 1, w))
        prev = w
    for j, (i1, w) in enumerate(marks):
        i2 = marks[j + 1][0] if j + 1 < len(marks) else len(days) - 1
        W.iloc[i1 + 1:i2 + 1] = w.values   # 成交日收盘建仓,次日起计收益
    r = (W * ret).sum(axis=1) - cost
    start = days[marks[0][0]] if marks else days[0]
    return r[r.index >= start]   # 含首个成交日(当天只有买入成本)


def perf(r: pd.Series) -> dict:
    if r.empty:
        return {}
    nav = (1 + r).cumprod()
    yrs = len(r) / 244
    ann = nav.iloc[-1] ** (1 / yrs) - 1 if yrs > 0 else np.nan
    vol = r.std() * np.sqrt(244)
    dd = (nav / nav.cummax() - 1).min()
    by_year = (1 + r).groupby(r.index.str[:4]).prod() - 1
    return {"ann_pct": round(ann * 100, 2), "vol_pct": round(vol * 100, 2),
            "sharpe": round(r.mean() / r.std() * np.sqrt(244), 2) if r.std() > 0 else None,
            "max_dd_pct": round(dd * 100, 2), "by_year_pct": {y: round(v * 100, 1) for y, v in by_year.items()}}


def main(argv=None) -> int:
    from db_util import connect_db
    from quality_factor_study import load_versions, pit_snapshot
    from services import v5_dim_history as vh
    from services.industry_normalize import normalize_industry
    from services.valuation_engine import _is_cycle_industry
    from v5_dim_d15 import _wide, d15_report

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
    v = load_versions(fin_lib, FIELDS)
    nc = load_namechange(args.namechange_dir)
    print(f"财报版本 {len(v)} 行;namechange {len(nc)} 行({time.time() - t0:.0f}s)", flush=True)

    lo = pd.Timestamp(args.start) - timedelta(days=800)
    hi = pd.Timestamp(args.end) + timedelta(days=200) if args.end else None
    close = _wide(st.read_daily(lo, hi, columns=["close"], adjust="qfq", lib=lib)["close"])
    b = st.read_panel(st.BASIC, lo, hi, columns=["total_mv", "turnover_rate", "pe_ttm", "pb", "dv_ttm"], lib=lib)
    basic = {c: _wide(b[c]).reindex(index=close.index, columns=close.columns) for c in b.columns}
    del b
    conn = connect_db(ro=True)
    srows = conn.execute("SELECT code, industry_sw, industry_sw2 FROM stocks").fetchall()
    conn.close()
    industry = pd.Series({c: (normalize_industry(i2) or i2) if i2 else (normalize_industry(i1) or i1 or "其他")
                          for c, i1, i2 in srows if c})
    cycle = pd.Series({c: _is_cycle_industry(i2, i1) for c, i1, i2 in srows if c})

    tdates = list(close.index)
    last_ok = tdates[-61] if len(tdates) > 61 else tdates[-1]
    end = min(args.end or last_ok, last_ok)
    dates = [d for d in tdates if args.start <= d <= end][::STEP]
    print(f"信号日 {len(dates)} 个:{dates[0]} ~ {dates[-1]}(行情 {time.time() - t0:.0f}s)", flush=True)

    panels = {k: {} for k in ("magic", "graham", "peg", "valuation_v5", "universe")}
    graham_parts = []
    for d in dates:
        day = pd.Timestamp(d)
        i = tdates.index(d)
        mv = basic["total_mv"].loc[d]
        f = fundamentals_on(pit_snapshot(v, day), day)
        f = f[~f["comp_type"].isin(FINANCIAL_COMP)]
        sts = st_codes_on(nc, day)
        live = mv.dropna()
        live = live[live >= live.quantile(0.20)]
        uni = [c for c in f.index if c in live.index and c not in sts]
        f = f.loc[uni]
        pe, pb = basic["pe_ttm"].loc[d], basic["pb"].loc[d]
        panels["magic"][d] = magic_formula(f, mv * 1e4)["score"]
        g = graham_count(f, mv, pe, pb, basic["dv_ttm"].loc[d], basic["dv_ttm"].iloc[max(0, i - 244)],
                         basic["dv_ttm"].iloc[max(0, i - 488)])
        panels["graham"][d] = g["count"]
        graham_parts.append(g.drop(columns="count").mean().rename(d))
        panels["peg"][d] = lynch_peg(f, pe)
        val = vh.valuation_day(pe, pb, industry, cycle)
        panels["valuation_v5"][d] = val.reindex(uni)
        panels["universe"][d] = pd.Series(1.0, index=uni)
    panels = {k: pd.DataFrame(p).T.reindex(index=dates, columns=close.columns) for k, p in panels.items()}
    print(f"信号算完({time.time() - t0:.0f}s)", flush=True)

    base, extra = de.baseline_factors(close, basic, industry, dates)
    lag = int(getattr(config, "IC_ENTRY_LAG", 1) or 0)
    out: dict = {"params": {"start": dates[0], "end": dates[-1], "step": STEP, "signal_dates": len(dates),
                            "n_list": N_LIST, "freq_list": FREQ_LIST, "buy_cost": BUY_COST, "sell_cost": SELL_COST,
                            "universe": "全 A 去金融、去 ST、去市值最小 20%(不限历史成分)",
                            "industry_for_baseline": "当前分类"},
                 "graham_pass_rate": pd.DataFrame(graham_parts).mean().round(3).to_dict(),
                 "graham_full_pass_median": int(np.median([(panels["graham"].loc[d] >= 7).sum() for d in dates])),
                 "d15": {}, "portfolios": {}, "overfit": {}}
    for k in ("magic", "graham", "peg"):
        r = d15_report(panels[k], close, base, extra, STEP, lag, tiers=None if k == "graham" else 5)
        out["d15"][k] = r
        print(f"[D15 {k}] 覆盖 {r['coverage_median']} | 20日 IC {r['ic_20d']['mean']} t {r['ic_20d']['nw_t']} | 残差 "
              f"{r['resid_ic_20d']['mean']} t {r['resid_ic_20d']['nw_t']} | 单调 {r.get('monotonicity')} | 档超额 "
              f"{r.get('tier_excess_20d_pct')} | 逐年 {r.get('ic_by_year')}", flush=True)

    sim_close = close.loc[dates[0]:]
    sim_ret = sim_close.pct_change(fill_method=None).fillna(0.0)
    ew = simulate(panels["universe"], sim_close, 10 ** 6, 20, sim_ret)
    out["portfolios"]["全市场等权(股票池)"] = perf(ew)
    v5top = panels["valuation_v5"].where(panels["valuation_v5"].ge(panels["valuation_v5"].quantile(0.8, axis=1), axis=0))
    out["portfolios"]["V5 估值最高档等权(季度)"] = perf(simulate(v5top.notna().astype(float).where(v5top.notna()),
                                                           sim_close, 10 ** 6, 60, sim_ret))
    print(f"[对照] 全市场等权 {out['portfolios']['全市场等权(股票池)']}", flush=True)
    print(f"[对照] V5 估值最高档 {out['portfolios']['V5 估值最高档等权(季度)']}", flush=True)
    for k in ("magic", "graham", "peg"):
        sc = panels[k]
        if k == "graham":   # 同分时用神奇公式打破平局
            sc = sc + panels["magic"].fillna(0) / 10
        runs, grid, keys = [], {}, []
        for n in N_LIST:
            for fq in FREQ_LIST:
                r = simulate(sc, sim_close, n, fq, sim_ret)
                runs.append(r)
                keys.append((n, fq))
                p = perf(r)
                out["portfolios"][f"{k} N={n} 每{fq}日"] = p
                grid[(n, fq)] = p.get("sharpe") or 0.0
        R = pd.concat(runs, axis=1).dropna().values
        best = int(np.argmax([grid[x] for x in keys]))
        ex = (pd.concat(runs, axis=1).dropna().sub(ew.reindex(pd.concat(runs, axis=1).dropna().index).fillna(0), axis=0))
        out["overfit"][k] = ofs.scan_overfit(R, best, grid, [list(N_LIST), list(FREQ_LIST)])
        out["overfit"][k]["best"] = {"n": keys[best][0], "freq": keys[best][1]}
        out["overfit"][k]["excess_vs_ew"] = ofs.scan_overfit(ex.values, best, None, None).get("dsr")
        bp = out["portfolios"][f"{k} N={keys[best][0]} 每{keys[best][1]}日"]
        print(f"[组合 {k}] 最优 N={keys[best][0]} 每{keys[best][1]}日:{bp} | 过拟合 DSR "
              f"{(out['overfit'][k].get('dsr') or {}).get('dsr')} PBO {(out['overfit'][k].get('pbo') or {}).get('pbo')} "
              f"平台 {(out['overfit'][k].get('plateau') or {}).get('score')}", flush=True)
        for n in N_LIST:
            print("   ", n, {fq: out["portfolios"][f"{k} N={n} 每{fq}日"].get("ann_pct") for fq in FREQ_LIST}, flush=True)
    out["seconds"] = round(time.time() - t0)
    if args.report:
        with open(args.report, "w", encoding="utf-8") as fh:
            json.dump(out, fh, ensure_ascii=False, indent=2, default=str)
        print("报告:", args.report)
    print("只读:未写库")
    return 0


if __name__ == "__main__":
    sys.exit(main())
