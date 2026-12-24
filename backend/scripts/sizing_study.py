#!/usr/bin/env python3
"""D14 第 3 条:选好的股票按风险分钱,比平均分更好吗?(只读,不写库)

    cd backend && ../venv-quant/bin/python scripts/sizing_study.py [--staging DIR] [--out x.json]

规则在看结果之前登记(SPEC)。只读到 2025-06-30,最终检验段(2025-07 起)不碰。
"""
from __future__ import annotations

import argparse
import json
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

SPEC = {
    "name": "position_sizing", "version": 1,
    "question": "同样的 15 只股票,按风险分配仓位(波动倒数 / 风险平价 / 最小方差 / 波动率目标)的夏普,是不是比等权高?",
    "universe": {"min_listed_days": 244, "drop_amount_frac": 0.2},
    "periods": {"train": ["2016-01-01", "2023-06-30"], "valid": ["2023-07-01", "2025-06-30"], "final": ["2025-07-01", None]},
    "horizon": 20,
    "primary_metric": "sharpe_diff",
    "selection": {"n": 15, "styles": {"动量": ["mom", 1], "反转": ["rise20", -1], "便宜": ["value", 1], "高股息": ["div", 1],
                                      "低波动": ["vol", -1], "低换手": ["turn", -1], "小市值": ["size", -1]}},
    "execution": "收盘后选股,次日收盘成交(停牌、涨幅 ≥ 9.5% 的跳过换下一只);每 20 个交易日调仓,分 4 份错开 5 天;买 0.13%、卖 0.18%",
    "rule": {"alpha": 0.0125, "test": "7 种选股的夏普差取平均,按 20 日分块自助抽样 2000 次,单侧。训练段 p < 0.0125(4 个方案),"
                                      "验证段方向相同,两段的平均最大回撤都不比等权差"},
    "seed": 7,
    "variants": {"波动倒数": {"w": "inv_vol", "cap": 2}, "风险平价": {"w": "erc", "cap": 2}, "最小方差": {"w": "min_var", "cap": 2},
                 "波动率目标": {"w": "equal", "target_vol": 0.20}},
    "limits": ["协方差要 250 天历史,训练段实际从 2017 年开始", "验证段只有两年,夏普差的误差很大,只看方向",
               "单只上限是等权的 2 倍", "波动率目标不加杠杆,空出来的现金按 0 利息算", "7 种选股互相相关,不是 7 份独立证据"],
}
BUY, SELL, TRANCHES = 0.0013, 0.0018, 4


# ── 怎么分钱:V 是这几只的协方差(日) ──

def cap_weights(w: np.ndarray, top: float) -> np.ndarray:
    """超过上限的部分按比例分给其他股票。"""
    w = w / w.sum()
    for _ in range(len(w)):
        over = w > top + 1e-12
        if not over.any():
            break
        free = w < top - 1e-12
        extra = (w[over] - top).sum()
        w = np.where(over, top, w)
        w[free] += extra * w[free] / w[free].sum()
    return w


def erc(V: np.ndarray, n_iter: int = 100) -> np.ndarray:
    """每只贡献一样多的风险(逐个坐标解一元二次方程)。"""
    n = len(V)
    x = 1 / np.sqrt(np.diag(V))
    for _ in range(n_iter):
        old = x.copy()
        for i in range(n):
            b = V[i] @ x - V[i, i] * x[i]
            x[i] = (-b + np.sqrt(b * b + 4 * V[i, i] / n)) / (2 * V[i, i])
        if np.abs(x / old - 1).max() < 1e-8:
            break
    return x / x.sum()


def min_var(V: np.ndarray, top: float) -> np.ndarray:
    from scipy.optimize import minimize

    n, k = len(V), 1 / np.trace(V) * len(V)
    r = minimize(lambda w: w @ V @ w * k, np.full(n, 1 / n), jac=lambda w: 2 * k * (V @ w), method="SLSQP", bounds=[(0, top)] * n,
                 constraints={"type": "eq", "fun": lambda w: w.sum() - 1, "jac": lambda w: np.ones(n)}, options={"ftol": 1e-9, "maxiter": 200})
    w = np.clip(r.x, 0, top)
    return w / w.sum()


def weights(v: dict, V: np.ndarray) -> np.ndarray:
    n, top = len(V), v.get("cap", 1) / len(V)
    w = {"equal": lambda: np.full(n, 1 / n), "inv_vol": lambda: cap_weights(1 / np.sqrt(np.diag(V)), top),
         "erc": lambda: cap_weights(erc(V), top), "min_var": lambda: min_var(V, top)}[v["w"]]()
    if "target_vol" in v:
        w = w * min(1.0, v["target_vol"] / float(np.sqrt(w @ V @ w * 244)))
    return w


# ── 净值 ──

def run_book(plan: list, ret: np.ndarray) -> tuple[np.ndarray, float]:
    """plan:[(成交日序号, 列号, 权重)],按时间排好。→ (每天的收益, 年换手)。成交日收盘换仓,费用记在当天。"""
    T, out, turn = len(ret), np.zeros(len(ret)), 0.0
    held, cash = np.zeros(ret.shape[1]), 1.0
    for k, (t, cols, w) in enumerate(plan):
        nav = held.sum() + cash
        new = np.zeros_like(held)
        new[cols] = w * nav
        d = new - held
        cost = BUY * d[d > 0].sum() - SELL * d[d < 0].sum()
        turn += np.abs(d).sum() / 2 / nav
        held, cash = new, nav - new.sum() - cost
        out[t] += (1 + out[t]) * (-cost / nav)
        for u in range(t + 1, (plan[k + 1][0] if k + 1 < len(plan) else T - 1) + 1):
            nav = held.sum() + cash
            held[cols] *= 1 + ret[u, cols]
            out[u] = (held.sum() + cash) / nav - 1
    return out, turn / max(1, T - plan[0][0]) * 244


def sharpe(r: np.ndarray, axis=0):
    return r.mean(axis=axis) / r.std(axis=axis) * np.sqrt(244)


def max_dd(r: np.ndarray) -> np.ndarray:
    nav = np.cumprod(1 + r, axis=0)
    return (nav / np.maximum(np.maximum.accumulate(nav, axis=0), 1) - 1).min(axis=0)


def compare(a: np.ndarray, b: np.ndarray, block: int = 20, n: int = 2000, seed: int = 7) -> dict:
    """a、b:天 × 选股 的日收益(方案、等权)。夏普差按选股取平均,同一批日子一起抽。"""
    T, rng = len(a), np.random.default_rng(seed)
    starts = rng.integers(0, T, (n, int(np.ceil(T / block))))
    idx = ((starts[..., None] + np.arange(block)) % T).reshape(n, -1)[:, :T]
    boot = np.array([(sharpe(a[i]) - sharpe(b[i])).mean() for i in idx])
    d = sharpe(a) - sharpe(b)
    return {"days": T, "sharpe": round(float(sharpe(a).mean()), 3), "sharpe_equal": round(float(sharpe(b).mean()), 3), "sharpe_diff": round(float(d.mean()), 3),
            "p": round(float((boot <= 0).mean()), 4), "ci90": [round(float(x), 3) for x in np.quantile(boot, [0.05, 0.95])],
            "ann_pct": round(float(a.mean() * 24400), 1), "ann_equal_pct": round(float(b.mean() * 24400), 1),
            "vol_pct": round(float(a.std(axis=0).mean() * np.sqrt(244) * 100), 1), "vol_equal_pct": round(float(b.std(axis=0).mean() * np.sqrt(244) * 100), 1),
            "max_dd_pct": round(float(max_dd(a).mean() * 100), 1), "max_dd_equal_pct": round(float(max_dd(b).mean() * 100), 1), "by_style": [round(float(x), 2) for x in d]}


def passed(res: dict, alpha: float) -> bool:
    t, v = res["train"], res["valid"]
    return t["sharpe_diff"] > 0 and t["p"] < alpha and v["sharpe_diff"] > 0 and all(x["max_dd_pct"] >= x["max_dd_equal_pct"] for x in (t, v))


def picks(m: dict, ret: pd.DataFrame, sel: dict, step: int):
    """每 step / TRANCHES 天给一次 (第几次, 成交日序号, 可买股票的暴露表, {选股: 代码})。只用成交日前一天收盘的暴露和股票池。"""
    pool, days = m["pool"], m["factors"].index
    by_day = dict(tuple(m["stocks"].drop(columns=["ret", "spec"]).groupby("date")))
    from services.risk_model import COV_DAYS

    for j, t in enumerate(range(COV_DAYS, len(days) - 1, step // TRANCHES)):
        prev = pool.index[pool.index.get_loc(days[t]) - 1]
        ok = {c[:6] for c in pool.columns[pool.loc[prev].to_numpy()]}
        day = by_day[days[t]].set_index("code")
        now = ret.iloc[t].reindex(day.index)
        day = day[day.index.isin(ok) & (now.notna() & (now < 0.095)).to_numpy() & day["cap"].notna().to_numpy()]
        yield j, t, day, {st: (day[col] * sign).sort_values(ascending=False, kind="stable").index[:sel["n"]] for st, (col, sign) in sel["styles"].items()}


def main() -> None:
    from services import risk_model as rm

    ap = argparse.ArgumentParser()
    ap.add_argument("--staging")
    ap.add_argument("--out")
    a = ap.parse_args()
    P, sel, step = SPEC["periods"], SPEC["selection"], SPEC["horizon"]
    m = rm.estimate(P["train"][0], P["valid"][1], staging=a.staging)
    f, s = m["factors"], m["stocks"]
    spec, ret, cap = (s.pivot(index="date", columns="code", values=c) for c in ("spec", "ret", "cap"))
    del s
    codes, R, days = list(ret.columns), ret.fillna(0).to_numpy(float), f.index
    pos = {c: i for i, c in enumerate(codes)}
    variants = {"等权": {"w": "equal"}, **SPEC["variants"]}
    plans = {(st, v, k): [] for st in sel["styles"] for v in variants for k in range(TRANCHES)}
    for j, t, day, chosen in picks(m, ret, sel, step):
        F, sv = rm.ewma_cov(f.iloc[:t]), rm.specific_var(spec.iloc[max(0, t - rm.COV_DAYS):t], cap.iloc[t - 1])
        for st, pick in chosen.items():
            X = rm.exposures(day.loc[pick], list(f.columns)).to_numpy()
            V = X @ F.to_numpy() @ X.T + np.diag(sv.reindex(pick).to_numpy())
            cols = np.array([pos[c] for c in pick])
            for v, cfg in variants.items():
                plans[st, v, j % TRANCHES].append((t, cols, weights(cfg, V)))
    daily, turn = {}, {}
    for v in variants:
        x = {st: [run_book(plans[st, v, k], R) for k in range(TRANCHES)] for st in sel["styles"]}
        daily[v] = pd.DataFrame({st: np.mean([r for r, _ in b], axis=0) for st, b in x.items()}, index=days)
        turn[v] = float(np.mean([q for b in x.values() for _, q in b]))
    first = days[rm.COV_DAYS + step]
    out: dict = {"spec": SPEC, "turnover_per_year": {k: round(q, 2) for k, q in turn.items()}, "styles": list(sel["styles"]), "results": {}}
    print("年换手", out["turnover_per_year"])
    for v in SPEC["variants"]:
        res = {}
        for seg in ("train", "valid"):
            lo, hi = P[seg]
            q = (days >= max(pd.Timestamp(lo), first)) & (days <= hi)
            res[seg] = compare(daily[v][q].to_numpy(), daily["等权"][q].to_numpy(), seed=SPEC["seed"])
        res["pass"] = passed(res, SPEC["rule"]["alpha"])
        out["results"][v] = res
        print(v, json.dumps(res, ensure_ascii=False))
    if a.out:
        with open(a.out, "w", encoding="utf-8") as fh:
            json.dump(out, fh, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
