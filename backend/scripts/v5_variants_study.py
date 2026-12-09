#!/usr/bin/env python3
"""V5 综合分变体 + 低波动 / 量能平稳排除条件(只读,给 Harry 定"技术面怎么处理"和"要不要加排除条件")。

    cd backend && python scripts/v5_variants_study.py                 # A 线上记录 + B 10 年估值维度
    cd backend && python scripts/v5_variants_study.py --part A --report /tmp/x.json

A. 线上 V5 记录(comprehensive_scores,能用的日子都用):
   - 现状:库里的 composite_v5
   - 线性基线:各维度分按 V5_WEIGHTS 加权平均(缺的维度按 50 分)—— 和下面两种同口径对比
   - 去技术面:线性基线去掉技术面、权重重新归一
   - 技术面反向:技术面用 100 − 分
   - 现状 + 排除:现状分,但当天低波动最差一档 / 量能平稳最差一档 / 两者之一的股票不选(置空)
   每种:20 日 RankIC(NW t)、每 5 个交易日调仓前 N 只扣成本的超额(和 D2 工具同一套函数)
B. 10 年(2016 起,每 20 个交易日):按当时数据重建的估值维度(D15 唯一过关的维度)最高档的 20 日超额,
   加 / 不加上面两个排除条件 —— 看排除条件在长样本里对"选最高档"有没有用
排除条件口径同 scripts/momentum_d15.py:低波动 = 24 日日收益标准差,量能平稳 = |当天量 / 25 日均量 − 1|;
最差一档 = 当天截面五分位最差的 20%。不写库。
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import timedelta
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import config  # noqa: E402
from services import d2_eval as de  # noqa: E402


def worst_masks(close: pd.DataFrame, vol: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """→ {"lowvol_worst": 布尔表, "vstab_worst": 布尔表}:True = 当天截面最差 20%(波动最大 / 量能偏离最大)。"""
    rets = close.pct_change(fill_method=None)
    sd = rets.rolling(24, min_periods=24).std(ddof=0)
    vavg = vol.rolling(25, min_periods=25).mean()
    dev = (vol / vavg.where(vavg > 0) - 1).abs()
    return {"lowvol_worst": sd.rank(axis=1, pct=True) > 0.8, "vstab_worst": dev.rank(axis=1, pct=True) > 0.8}


def variants(scores: dict[str, pd.DataFrame], masks: dict[str, pd.DataFrame]) -> dict[str, pd.DataFrame]:
    from services.v5_scorer import V5_WEIGHTS

    comp = scores["composite_v5"]
    dims = {k: scores[k].reindex(index=comp.index, columns=comp.columns) for k in V5_WEIGHTS if k in scores}

    def lin(drop=(), flip=()):
        num = den = 0
        for k, w in V5_WEIGHTS.items():
            if k in drop or k not in dims:
                continue
            s = dims[k].fillna(50)
            num = num + (100 - s if k in flip else s) * w
            den += w
        return (num / den).where(comp.notna())

    lv = masks["lowvol_worst"].reindex(index=comp.index, columns=comp.columns, fill_value=False).astype(bool)
    vs = masks["vstab_worst"].reindex(index=comp.index, columns=comp.columns, fill_value=False).astype(bool)
    return {"现状": comp, "线性基线": lin(), "去技术面": lin(drop=("technical",)), "技术面反向": lin(flip=("technical",)),
            "现状+排除高波动": comp.mask(lv), "现状+排除量能乱": comp.mask(vs), "现状+两者都排除": comp.mask(lv | vs)}


def evaluate_set(sigs: dict, close: pd.DataFrame, lag: int, h: int, step: int, top_n: int, cost: float) -> dict:
    fwd = de.forward_returns(close, h, lag)
    fwd_step = de.forward_returns(close, step, lag)
    out = {}
    for name, s in sigs.items():
        ic = de.rank_ic_series(s, fwd.reindex(index=s.index))
        rows = s.iloc[::step]
        t = de.topn_excess(rows, fwd_step.reindex(index=rows.index), 1, top_n=top_n, round_trip_bps=cost)
        out[name] = {"ic_mean": round(float(ic.mean()), 4) if len(ic) else None,
                     "ic_nw_t": round(de.nw_t(ic.values, h - 1), 2) if len(ic) else None, "ic_days": int(len(ic)),
                     "topn_periods": int(len(t)),
                     "topn_excess_mean_pct": round(float(t["excess"].mean()) * 100, 3) if len(t) else None,
                     "topn_excess_cum_pct": round(float((1 + t["excess"]).prod() - 1) * 100, 1) if len(t) else None,
                     "topn_turnover": round(float(t["turnover"].mean()), 2) if len(t) else None}
    return out


def part_a(a, lib, st) -> dict:
    from scripts.v5_d2_evaluation import load_scores, to_trading_dates

    conn = sqlite3.connect(f"file:{config.DB_PATH}?mode=ro", uri=True, timeout=30)
    try:
        span = conn.execute("""SELECT MIN(calc_date), MAX(calc_date) FROM comprehensive_scores
                               WHERE composite_v5 IS NOT NULL AND length(v5_breakdown_json) > 5""").fetchone()
        scores = load_scores(conn, span[0], span[1], dims=True)
    finally:
        conn.close()
    lo = pd.Timestamp(span[0]) - timedelta(days=60)
    px = st.read_daily(lo, None, columns=["close", "volume"], adjust="qfq", lib=lib)
    close = px["close"].unstack("ts_code")
    vol = px["volume"].unstack("ts_code")
    for x in (close, vol):
        x.index = [pd.Timestamp(d).strftime("%Y-%m-%d") for d in x.index]
        x.columns = [str(c)[:6] for c in x.columns]
    tdates = list(close.index)
    scores = {k: to_trading_dates(v, tdates) for k, v in scores.items()}
    last_ok = tdates[-(a.horizon + 2)]
    scores = {k: v[v.index <= last_ok] for k, v in scores.items()}
    sigs = variants(scores, worst_masks(close, vol))
    lag = int(getattr(config, "IC_ENTRY_LAG", 1) or 0)
    res = evaluate_set(sigs, close, lag, a.horizon, a.step, a.top_n, a.cost_bps)
    days = scores["composite_v5"].index
    return {"span": [str(days.min()), str(days.max())], "score_days": int(len(days)), "results": res}


def part_b(a, lib, st) -> dict:
    from scripts.v5_dim_d15 import _wide, build_dims
    from services.industry_normalize import normalize_industry
    from services.valuation_engine import _is_cycle_industry

    conn = sqlite3.connect(f"file:{config.DB_PATH}?mode=ro", uri=True, timeout=30)
    srows = conn.execute("SELECT id, code, industry_sw, industry_sw2 FROM stocks").fetchall()
    conn.close()
    industry = pd.Series({c: (normalize_industry(i2) or i2) if i2 else (normalize_industry(i1) or i1 or "其他")
                          for _, c, i1, i2 in srows if c})
    cycle = pd.Series({c: _is_cycle_industry(i2, i1) for _, c, i1, i2 in srows if c})
    lo = pd.Timestamp(a.b_start) - timedelta(days=420)
    px = st.read_daily(lo, None, columns=["close", "volume"], adjust="qfq", lib=lib)
    close, vol = _wide(px["close"]), _wide(px["volume"])
    del px
    b = st.read_panel(st.BASIC, lo, None, columns=["total_mv", "turnover_rate", "pe_ttm", "pb"], lib=lib)
    basic = {c: _wide(b[c]).reindex(index=close.index, columns=close.columns) for c in b.columns}
    del b
    tdates = list(close.index)
    dates = [d for d in tdates if a.b_start <= d <= tdates[-61]][::20]
    panels = build_dims(["valuation"], dates, close, {}, basic, industry, cycle, {}, {}, {}, log=lambda *_: None)
    val = panels["valuation"]
    m = worst_masks(close, vol)
    lv, vs = (m[k].reindex(index=val.index, columns=val.columns, fill_value=False).astype(bool) for k in m)
    lag = int(getattr(config, "IC_ENTRY_LAG", 1) or 0)
    fwd = de.forward_returns(close, 20, lag).reindex(index=val.index)
    out = {}
    for name, keep in {"估值最高档": None, "+排除高波动": lv, "+排除量能乱": vs, "+两者都排除": lv | vs}.items():
        ex, sizes = [], []
        for d in val.index:
            v, f = val.loc[d], fwd.loc[d]
            ok = v.notna() & f.notna()
            if ok.sum() < 100:
                continue
            top = ok & (v == v[ok].max())
            if keep is not None:
                top &= ~keep.loc[d]
            if top.sum() < 10:
                continue
            ex.append(float(f[top].mean() - f[ok].mean()))
            sizes.append(int(top.sum()))
        s = pd.Series(ex)
        out[name] = {"periods": len(ex), "excess_20d_mean_pct": round(float(s.mean()) * 100, 3) if len(s) else None,
                     "nw_t": round(de.nw_t(s.values, 0), 2) if len(s) else None,
                     "win_rate": round(float((s > 0).mean()), 2) if len(s) else None,
                     "top_size_median": int(np.median(sizes)) if sizes else None}
    return {"start": dates[0], "end": dates[-1], "signal_dates": len(dates), "results": out}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--part", default="AB")
    ap.add_argument("--horizon", type=int, default=20)
    ap.add_argument("--step", type=int, default=5)
    ap.add_argument("--top-n", type=int, default=20)
    ap.add_argument("--cost-bps", type=float, default=30.0)
    ap.add_argument("--b-start", default="2016-01-01")
    ap.add_argument("--report", default=None)
    a = ap.parse_args(argv)
    from services import arctic_store as st

    lib = st.get_library(st.LIB_CN, create=False)
    out = {}
    if "A" in a.part:
        out["A"] = part_a(a, lib, st)
        print(f"A 线上 V5 {out['A']['span']}({out['A']['score_days']} 个评分日)", flush=True)
        for k, r in out["A"]["results"].items():
            print(f"  {k:10s} IC {r['ic_mean']} t {r['ic_nw_t']} | 前{a.top_n}扣费超额 每期 {r['topn_excess_mean_pct']}% "
                  f"累计 {r['topn_excess_cum_pct']}% 换手 {r['topn_turnover']}", flush=True)
    if "B" in a.part:
        out["B"] = part_b(a, lib, st)
        print(f"B 估值维度 {out['B']['start']} ~ {out['B']['end']}({out['B']['signal_dates']} 期)", flush=True)
        for k, r in out["B"]["results"].items():
            print(f"  {k:8s} 20日超额 {r['excess_20d_mean_pct']}% t {r['nw_t']} 胜率 {r['win_rate']} 档内 {r['top_size_median']} 只",
                  flush=True)
    if a.report:
        with open(a.report, "w", encoding="utf-8") as fh:
            json.dump(out, fh, ensure_ascii=False, indent=2, default=str)
    print("只读:未写库")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
