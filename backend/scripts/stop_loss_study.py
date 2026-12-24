#!/usr/bin/env python3
"""D14 第 6 条:加止损划算吗?(只读,不写库)

    cd backend && ../venv-quant/bin/python scripts/stop_loss_study.py [--staging DIR] [--out x.json]

选股、调仓、费用和 sizing_study 一样,等权。规则在看结果之前登记(SPEC)。只读到 2025-06-30,最终检验段不碰。
"""
from __future__ import annotations

import argparse
import json
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from scripts import sizing_study as z  # noqa: E402

SPEC = {
    "name": "stop_loss", "version": 1,
    "question": "等权 15 只、每 20 个交易日调仓的组合,加止损之后夏普是不是更高、回撤是不是更小?",
    "universe": z.SPEC["universe"], "periods": z.SPEC["periods"], "horizon": 20, "primary_metric": "sharpe_diff",
    "selection": z.SPEC["selection"], "execution": z.SPEC["execution"] + "。止损:收盘触发,次日收盘卖(跌幅 ≥ 9.5% 或停牌顺延),钱留到下次调仓",
    "rule": {"alpha": 0.0125, "min_diff": 0.10, "test": "7 种选股的夏普差取平均,按 20 日分块自助抽样 2000 次,单侧。训练段 p < 0.0125 且差 ≥ 0.10,"
                                                         "验证段方向相同,两段的平均最大回撤都不比不止损差"},
    "seed": 7,
    "variants": {"个股亏 10%": {"kind": "entry", "x": 0.10}, "个股亏 20%": {"kind": "entry", "x": 0.20}, "个股从高点回落 15%": {"kind": "trail", "x": 0.15},
                 "组合从高点回落 10% 减半": {"kind": "book", "x": 0.10, "window": 60, "scale": 0.5}},
    "limits": ["训练段实际从 2017 年开始;验证段只有两年,只看方向", "成本价从买进那天算,连续持有不重置;止损后下次调仓还选中就重新买",
               "组合止损看不止损的净值离 60 日高点多远,回到 10% 以内就恢复满仓", "现金按 0 利息算", "收盘价成交,没有算盘中止损"],
}


def run_stop(plan: list, ret: np.ndarray, traded: np.ndarray, kind: str, x: float) -> tuple[np.ndarray, int]:
    """同 z.run_book,多了个股止损。traded:当天有没有成交。→ (每天的收益, 止损次数)。"""
    T, n = ret.shape
    out, stops = np.zeros(T), 0
    held, ref, cur, cash = np.zeros(n), np.ones(n), np.ones(n), 1.0
    for k, (t, cols, w) in enumerate(plan):
        nav = held.sum() + cash
        new = np.zeros(n)
        new[cols] = w * nav
        fresh = (new > 0) & (held <= 0)
        ref[fresh] = cur[fresh] = 1.0
        d = new - held
        cost = z.BUY * d[d > 0].sum() - z.SELL * d[d < 0].sum()
        held, cash = new, nav - new.sum() - cost
        out[t] += (1 + out[t]) * (-cost / nav)
        due = np.zeros(len(cols), bool)
        for u in range(t + 1, (plan[k + 1][0] if k + 1 < len(plan) else T - 1) + 1):
            nav, r = held.sum() + cash, ret[u, cols]
            held[cols] *= 1 + r
            cur[cols] *= 1 + r
            if kind == "trail":
                ref[cols] = np.maximum(ref[cols], cur[cols])
            sell = due & traded[u, cols] & (r > -0.095) & (held[cols] > 0)
            if sell.any():
                c = cols[sell]
                cash += held[c].sum() * (1 - z.SELL)
                held[c] = 0.0
                stops += int(sell.sum())
            due = (held[cols] > 0) & (cur[cols] <= ref[cols] * (1 - x))
            out[u] = (held.sum() + cash) / nav - 1
    return out, stops


def book_stop(r: np.ndarray, x: float, window: int, scale: float) -> tuple[np.ndarray, int]:
    """r:不止损的日收益。收盘看离高点多远,次日收盘换仓,再下一天起按新仓位算。"""
    nav = pd.Series(np.cumprod(1 + r))
    s = np.where(nav < nav.rolling(window, min_periods=1).max() * (1 - x), scale, 1.0)
    at = np.concatenate([[1.0], s[:-1]])                                       # 当天收盘换到的仓位
    held = np.concatenate([[1.0], at[:-1]])                                    # 当天收益用的仓位
    d = at - held
    return held * r - np.where(d > 0, d * z.BUY, -d * z.SELL), int((d < 0).sum())


def passed(res: dict, rule: dict) -> bool:
    return z.passed(res, rule["alpha"]) and res["train"]["sharpe_diff"] >= rule["min_diff"]


def main() -> None:
    from services import risk_model as rm

    ap = argparse.ArgumentParser()
    ap.add_argument("--staging")
    ap.add_argument("--out")
    a = ap.parse_args()
    P, sel, step = SPEC["periods"], SPEC["selection"], SPEC["horizon"]
    m = rm.estimate(P["train"][0], P["valid"][1], staging=a.staging)
    ret, days = m["stocks"].pivot(index="date", columns="code", values="ret"), m["factors"].index
    R, traded, pos = ret.fillna(0).to_numpy(float), ret.notna().to_numpy(), {c: i for i, c in enumerate(ret.columns)}
    plans = {(st, k): [] for st in sel["styles"] for k in range(z.TRANCHES)}
    for j, t, _, chosen in z.picks(m, ret, sel, step):
        for st, pick in chosen.items():
            plans[st, j % z.TRANCHES].append((t, np.array([pos[c] for c in pick]), np.full(len(pick), 1 / len(pick))))
    base = {k: z.run_book(p, R)[0] for k, p in plans.items()}
    years, first = len(days[rm.COV_DAYS:]) / 244, days[rm.COV_DAYS + step]
    mean = lambda x: pd.DataFrame({st: np.mean([x[st, k] for k in range(z.TRANCHES)], axis=0) for st in sel["styles"]}, index=days)  # noqa: E731
    b, out = mean(base), {"spec": SPEC, "styles": list(sel["styles"]), "stops_per_year": {}, "results": {}}
    for v, cfg in SPEC["variants"].items():
        got = {k: book_stop(base[k], cfg["x"], cfg["window"], cfg["scale"]) if cfg["kind"] == "book" else run_stop(p, R, traded, cfg["kind"], cfg["x"])
               for k, p in plans.items()}
        out["stops_per_year"][v] = round(float(np.mean([n for _, n in got.values()])) / years, 1)
        x, res = mean({k: r for k, (r, _) in got.items()}), {}
        for seg in ("train", "valid"):
            lo, hi = P[seg]
            q = (days >= max(pd.Timestamp(lo), first)) & (days <= hi)
            res[seg] = z.compare(x[q].to_numpy(), b[q].to_numpy(), seed=SPEC["seed"])
        res["pass"] = passed(res, SPEC["rule"])
        out["results"][v] = res
        print(v, "一年止损", out["stops_per_year"][v], json.dumps(res, ensure_ascii=False))
    if a.out:
        with open(a.out, "w", encoding="utf-8") as fh:
            json.dump(out, fh, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
