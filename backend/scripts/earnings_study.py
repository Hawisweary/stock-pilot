#!/usr/bin/env python3
"""D14 第 7 条:财报前后要不要动仓位?(只读,不写库)

    cd backend && ../venv-quant/bin/python scripts/earnings_study.py --fin DIR [--staging DIR] [--out x.json]

选股、调仓、费用和 sizing_study 一样,等权。规则在看结果之前登记(SPEC)。只读到 2025-06-30,最终检验段不碰。
--fin:Tushare 财报下载目录(income/、fina_indicator/ 每季一个 parquet)。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from scripts import sizing_study as z  # noqa: E402

SPEC = {
    "name": "earnings_position", "version": 1,
    "question": "财报前后躲开,或财报反应差就卖,夏普是不是比一直拿着高、回撤是不是更小?",
    "universe": z.SPEC["universe"], "periods": z.SPEC["periods"], "horizon": 20, "primary_metric": "sharpe_diff",
    "selection": z.SPEC["selection"], "execution": z.SPEC["execution"] + "。等权。财报日 = 公告日当天或之后第一个交易日;躲开时收盘卖、收盘买回同一只,停牌和涨跌停顺延",
    "rule": {"alpha": 0.0125, "min_diff": 0.10, "test": "7 种选股的夏普差取平均,按 20 日分块自助抽样 2000 次,单侧。训练段 p < 0.0125 且差 ≥ 0.10,"
                                                         "验证段方向相同,两段的平均最大回撤都不比一直拿着差"},
    "seed": 7,
    "variants": {"前 1 天卖、后 1 天买回": {"out": [-1, 1]}, "前 5 天卖、后 1 天买回": {"out": [-5, 1]},
                 "财报后两天跑输 5% 就卖": {"bad": -0.05}, "不买 5 天内要出财报的": {"skip": 5}},
    "limits": ["训练段实际从 2017 年开始;验证段只有两年,只看方向", "用的是实际公告日,当时只知道预约日(可能改期),所以前两种和最后一种略偏乐观",
               "年报和一季报常在同一天出,算一次", "业绩预告、快报没算", "卖出后的钱按 0 利息算,跑输就卖的留到下次调仓"],
}


def load_events(fin: str) -> pd.DataFrame:
    """→ 代码(6 位)、公告日:每份定期报告第一次公告的日期,同一天只留一条。"""
    rows = []
    for table, col in (("income", "f_ann_date"), ("fina_indicator", "ann_date")):
        for p in sorted(Path(fin, table).glob("*.parquet")):
            d = pd.read_parquet(p, columns=["ts_code", "end_date", col]).rename(columns={col: "ann"})
            rows.append(d.dropna())
    e = pd.concat(rows)
    e["ann"], e["end"] = pd.to_datetime(e["ann"]), pd.to_datetime(e["end_date"])
    e = e.groupby(["ts_code", "end"], as_index=False)["ann"].min()
    e = e[(e["ann"] - e["end"]).dt.days.between(1, 200)]                       # 上市时补披露的旧报告不算
    return pd.DataFrame({"code": e["ts_code"].str[:6], "ann": e["ann"]}).drop_duplicates().reset_index(drop=True)


def event_days(events: pd.DataFrame, days: pd.DatetimeIndex, codes: list) -> np.ndarray:
    """→ 日期 × 代码 bool:当天是财报日(公告日当天或之后第一个交易日)。"""
    out, pos = np.zeros((len(days), len(codes)), bool), {c: i for i, c in enumerate(codes)}
    e = events[events["code"].isin(pos) & (events["ann"] >= days[0]) & (events["ann"] <= days[-1])]
    out[days.searchsorted(e["ann"]), e["code"].map(pos).to_numpy(int)] = True
    return out


def spread(ev: np.ndarray, a: int, b: int) -> np.ndarray:
    """财报日的第 a 天到第 b 天(含)都标上。"""
    out, T = np.zeros_like(ev), len(ev)
    for k in range(a, b + 1):
        lo, hi = max(0, k), min(T, T + k)
        out[lo:hi] |= ev[lo - k:hi - k]
    return out


def run_events(plan: list, ret: np.ndarray, traded: np.ndarray, out_mask: np.ndarray | None = None, bad: np.ndarray | None = None) -> tuple[np.ndarray, int]:
    """同 z.run_book。out_mask:这天收盘不该拿着;bad:这天收盘看到反应差,次日收盘卖,到下次调仓为止。→ (每天的收益, 中途卖出次数)。"""
    T, n = ret.shape
    res, sells = np.zeros(T), 0
    slot, on, cash = np.zeros(n), np.zeros(n, bool), 1.0                       # slot:每只名下的钱(拿着股票或等着买回)
    for k, (t, cols, w) in enumerate(plan):
        nav, held = slot.sum() + cash, slot * on
        slot, on = np.zeros(n), np.zeros(n, bool)
        slot[cols] = w * nav
        on[cols] = True if out_mask is None else ~out_mask[t, cols]
        d = slot * on - held
        cost = z.BUY * d[d > 0].sum() - z.SELL * d[d < 0].sum()
        cash = nav - slot.sum() - cost
        res[t] = (1 + res[t]) * (1 - cost / nav) - 1
        due = np.zeros(len(cols), bool)
        v, h = slot[cols], on[cols]
        for u in range(t + 1, (plan[k + 1][0] if k + 1 < len(plan) else T - 1) + 1):
            nav, r = v.sum() + cash, ret[u, cols]
            v = v * np.where(h, 1 + r, 1.0)
            want = h.copy() if out_mask is None else ~out_mask[u, cols]
            want &= ~due
            sell, buy = h & ~want & traded[u, cols] & (r > -0.095), ~h & want & traded[u, cols] & (r < 0.095)
            v = v * np.where(sell, 1 - z.SELL, 1.0) * np.where(buy, 1 - z.BUY, 1.0)
            h = (h & ~sell) | buy
            sells += int(sell.sum())
            if bad is not None:
                due |= bad[u, cols] & h
            res[u] = (v.sum() + cash) / nav - 1
        slot[cols], on[cols] = v, h
    return res, sells


def reaction(R: np.ndarray, ev: np.ndarray, th: float) -> np.ndarray:
    """财报日和后一天合起来跑输全市场平均多于 th → 在后一天标上。"""
    x = R - R.mean(axis=1, keepdims=True)
    two = np.zeros_like(x)
    two[1:] = x[1:] + x[:-1]
    return spread(ev, 1, 1) & (two < th)


def around(R: np.ndarray, ev: np.ndarray, ok: np.ndarray, lo: int = -10, hi: int = 20) -> dict:
    """财报日前后每天:相对股票池平均的收益、波动是平时的几倍。ok:当天在股票池里且有成交。"""
    base = np.where(ok, R, np.nan)
    x = base - np.nanmean(base, axis=1, keepdims=True)
    normal = np.nanstd(x)
    t, c = np.nonzero(ev & ok)
    keep = (t + lo >= 0) & (t + hi < len(R))
    t, c = t[keep], c[keep]
    m = np.array([[np.nanmean(q := x[t + k, c]), np.nanstd(q) / normal] for k in range(lo, hi + 1)])
    return {"events": int(len(t)), "day": list(range(lo, hi + 1)), "excess_pct": (m[:, 0] * 100).round(3).tolist(), "vol_ratio": m[:, 1].round(2).tolist()}


def main() -> None:
    from scripts.stop_loss_study import passed
    from services import risk_model as rm

    ap = argparse.ArgumentParser()
    ap.add_argument("--fin", required=True)
    ap.add_argument("--staging")
    ap.add_argument("--out")
    a = ap.parse_args()
    P, sel, step = SPEC["periods"], SPEC["selection"], SPEC["horizon"]
    m = rm.estimate(P["train"][0], P["valid"][1], staging=a.staging)
    ret, days = m["stocks"].pivot(index="date", columns="code", values="ret"), m["factors"].index
    codes = list(ret.columns)
    R, traded, pos = ret.fillna(0).to_numpy(float), ret.notna().to_numpy(), {c: i for i, c in enumerate(codes)}
    ev = event_days(load_events(a.fin), days, codes)
    pool = m["pool"].copy()
    pool.columns = [c[:6] for c in pool.columns]
    in_pool = pool.loc[:, ~pool.columns.duplicated()].reindex(index=days, columns=codes, fill_value=False).to_numpy(bool)
    soon = spread(ev, -SPEC["variants"]["不买 5 天内要出财报的"]["skip"], -1)
    plans = {(st, s, k): [] for st in sel["styles"] for s in (0, 1) for k in range(z.TRANCHES)}
    for j, t, day, chosen in z.picks(m, ret, sel, step):
        later = day[~soon[t, [pos[c] for c in day.index]]]
        for st, (col, sign) in sel["styles"].items():
            alt = (later[col] * sign).sort_values(ascending=False, kind="stable").index[:sel["n"]]
            for s, p in ((0, chosen[st]), (1, alt)):
                plans[st, s, j % z.TRANCHES].append((t, np.array([pos[c] for c in p]), np.full(len(p), 1 / len(p))))
    first = days[rm.COV_DAYS + step]
    years = (len(days) - rm.COV_DAYS) / 244
    mean = lambda x: pd.DataFrame({st: np.mean([x[st, k] for k in range(z.TRANCHES)], axis=0) for st in sel["styles"]}, index=days)  # noqa: E731
    keys = [(st, k) for st in sel["styles"] for k in range(z.TRANCHES)]
    b = mean({(st, k): z.run_book(plans[st, 0, k], R)[0] for st, k in keys})
    q = np.asarray(days <= P["train"][1])
    out: dict = {"spec": SPEC, "styles": list(sel["styles"]), "around": {"train": around(R[q], ev[q], (in_pool & traded)[q]), "valid": around(R[~q], ev[~q], (in_pool & traded)[~q])},
                 "sells_per_year": {}, "results": {}}
    for seg, x in out["around"].items():
        print(seg, json.dumps(x, ensure_ascii=False))
    for v, cfg in SPEC["variants"].items():
        got = {}
        for st, k in keys:
            if "skip" in cfg:
                got[st, k] = (z.run_book(plans[st, 1, k], R)[0], 0)
            elif "bad" in cfg:
                got[st, k] = run_events(plans[st, 0, k], R, traded, bad=reaction(R, ev, cfg["bad"]))
            else:
                got[st, k] = run_events(plans[st, 0, k], R, traded, out_mask=spread(ev, cfg["out"][0], cfg["out"][1] - 1))
        out["sells_per_year"][v] = round(float(np.mean([n for _, n in got.values()])) / years, 1)
        x, res = mean({k: r for k, (r, _) in got.items()}), {}
        for seg in ("train", "valid"):
            lo, hi = P[seg]
            q = (days >= max(pd.Timestamp(lo), first)) & (days <= hi)
            res[seg] = z.compare(x[q].to_numpy(), b[q].to_numpy(), seed=SPEC["seed"])
        res["pass"] = passed(res, SPEC["rule"])
        out["results"][v] = res
        print(v, "一年中途卖", out["sells_per_year"][v], json.dumps(res, ensure_ascii=False))
    if a.out:
        with open(a.out, "w", encoding="utf-8") as fh:
            json.dump(out, fh, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
