#!/usr/bin/env python3
"""D14 第 4 条:限制组合顺带带上的行业和风格偏离,会更稳吗?(只读,不写库)

    cd backend && ../venv-quant/bin/python scripts/exposure_study.py [--staging DIR] [--out x.json]

选股、调仓、费用和 sizing_study 一样,等权,只改"选哪 15 只"。规则在看结果之前登记(SPEC)。只读到 2025-06-30,最终检验段不碰。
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
    "name": "exposure_limits", "version": 1,
    "question": "选 15 只股票时限制行业集中和其他风格的偏离,夏普是不是比不限制高、回撤是不是更小?",
    "universe": z.SPEC["universe"], "periods": z.SPEC["periods"], "horizon": 20, "primary_metric": "sharpe_diff",
    "selection": z.SPEC["selection"], "execution": z.SPEC["execution"] + "。等权",
    "rule": {"alpha": 0.0125, "min_diff": 0.10, "test": "7 种选股的夏普差取平均,按 20 日分块自助抽样 2000 次,单侧。训练段 p < 0.0125 且差 ≥ 0.10,"
                                                         "验证段方向相同,两段的平均最大回撤都不比不限制差"},
    "seed": 7,
    "variants": {"行业最多 3 只": {"per_ind": 3}, "其他风格偏离 ≤ 0.5": {"style": 0.5}, "行业和风格都限": {"per_ind": 3, "style": 0.5},
                 "信号先去掉行业和其他风格": {"neutral": True}},
    "limits": ["训练段实际从 2017 年开始;验证段只有两年,只看方向", "选股靠的那个风格不限;偏离 = 15 只平均减股票池平均,单位是标准差",
               "限制时只在该信号排名前 150 里换", "行业用当时的申万一级", "相对股票池的跟踪误差和信息比率只作参考,不参与判定"],
}
CANDIDATES, PENALTY = 150, 20.0


def limited(score: np.ndarray, E: np.ndarray, center: np.ndarray, ind: np.ndarray, n: int, per_ind: int | None, style: float | None) -> np.ndarray:
    """score:候选的信号(高到低排好);E:候选 × 其他风格;center:股票池平均。→ 选中的 n 个下标。
    先按排名取、行业满了跳过;再一只一只换,目标 = 信号平均 − 罚分 × 超限平方和,直到换不出更好的。"""
    cap = per_ind or n
    pick, count = [], {}
    for i in range(len(score)):
        if count.get(ind[i], 0) < cap:
            pick.append(i)
            count[ind[i]] = count.get(ind[i], 0) + 1
            if len(pick) == n:
                break
    pick = np.array(pick)
    if style is None or len(pick) < n:
        return pick
    over = lambda d: (np.maximum(np.abs(d) - style, 0) ** 2).sum(-1)  # noqa: E731
    X = E - center
    for _ in range(4 * n):
        rest = np.setdiff1d(np.arange(len(score)), pick)
        mean = X[pick].mean(0)
        now = score[pick].mean() - PENALTY * over(mean)
        gain = score[pick].mean() + (score[rest][None, :] - score[pick][:, None]) / n - PENALTY * over(mean + (X[rest][None] - X[pick][:, None]) / n)
        cnt = np.array([(ind[pick] == ind[j]).sum() for j in rest])
        gain[(cnt[None, :] - (ind[pick][:, None] == ind[rest][None, :])) >= cap] = -np.inf
        a, b = np.unravel_index(np.argmax(gain), gain.shape)
        if gain[a, b] <= now + 1e-12:
            break
        pick[a] = rest[b]
    return pick


def neutral(score: np.ndarray, E: np.ndarray, ind: np.ndarray) -> np.ndarray:
    """信号对其他风格和行业回归,取剩下的部分。"""
    X = np.column_stack([E, pd.get_dummies(pd.Series(ind)).to_numpy(float)])
    return score - X @ np.linalg.lstsq(X, score, rcond=None)[0]


def choose(day: pd.DataFrame, col: str, sign: int, cfg: dict, n: int, styles: list) -> pd.Index:
    s, others = (day[col] * sign).to_numpy(float), [k for k in styles if k != col]
    E, ind = day[others].to_numpy(float), day["industry"].to_numpy()
    if cfg.get("neutral"):
        return day.index[np.argsort(-neutral(s, E, ind), kind="stable")[:n]]
    o = np.argsort(-s, kind="stable")[:CANDIDATES]
    return day.index[o[limited(s[o], E[o], E.mean(0), ind[o], n, cfg.get("per_ind"), cfg.get("style"))]]


def main() -> None:
    from scripts.stop_loss_study import passed
    from services import risk_model as rm

    ap = argparse.ArgumentParser()
    ap.add_argument("--staging")
    ap.add_argument("--out")
    a = ap.parse_args()
    P, sel, step, keys = SPEC["periods"], SPEC["selection"], SPEC["horizon"], list(rm.STYLES)
    m = rm.estimate(P["train"][0], P["valid"][1], staging=a.staging)
    ret, days = m["stocks"].pivot(index="date", columns="code", values="ret"), m["factors"].index
    R, pos = ret.fillna(0).to_numpy(float), {c: i for i, c in enumerate(ret.columns)}
    variants = {"不限制": None, **SPEC["variants"]}
    plans = {(st, v, k): [] for st in sel["styles"] for v in variants for k in range(z.TRANCHES)}
    pool_r, drift = np.zeros(len(days)), {v: [] for v in variants}
    for j, t, day, chosen in z.picks(m, ret, sel, step):
        pool_r[t + 1:t + 1 + step // z.TRANCHES] = R[t + 1:t + 1 + step // z.TRANCHES][:, [pos[c] for c in day.index]].mean(axis=1)
        center = day[keys].mean()
        for st, (col, sign) in sel["styles"].items():
            for v, cfg in variants.items():
                p = chosen[st] if cfg is None else choose(day, col, sign, cfg, sel["n"], keys)
                plans[st, v, j % z.TRANCHES].append((t, np.array([pos[c] for c in p]), np.full(len(p), 1 / len(p))))
                g = day.loc[p]
                drift[v].append([(g[keys].mean() - center).drop(col).abs().mean(), (g["industry"].value_counts()).iloc[0], (g[col].mean() - center[col]) * sign])
    daily, turn = {}, {}
    for v in variants:
        x = {st: [z.run_book(plans[st, v, k], R) for k in range(z.TRANCHES)] for st in sel["styles"]}
        daily[v] = pd.DataFrame({st: np.mean([r for r, _ in b], axis=0) for st, b in x.items()}, index=days)
        turn[v] = float(np.mean([q for b in x.values() for _, q in b]))
    first = days[rm.COV_DAYS + step]
    out: dict = {"spec": SPEC, "styles": list(sel["styles"]), "results": {}, "about": {
        v: dict(zip(("其他风格平均偏离", "最大行业几只", "自己的风格偏离"), np.mean(d, axis=0).round(2).tolist()), 年换手=round(turn[v], 2)) for v, d in drift.items()}}
    for v, q in out["about"].items():
        print(v, q)
    ir = lambda r, b: (r.sub(b, axis=0).mean() / r.sub(b, axis=0).std() * np.sqrt(244))  # noqa: E731
    for v in SPEC["variants"]:
        res = {}
        for seg in ("train", "valid"):
            lo, hi = P[seg]
            q = (days >= max(pd.Timestamp(lo), first)) & (days <= hi)
            b = pd.Series(pool_r[q], index=days[q])
            res[seg] = z.compare(daily[v][q].to_numpy(), daily["不限制"][q].to_numpy(), seed=SPEC["seed"]) | {
                "ir": round(float(ir(daily[v][q], b).mean()), 2), "ir_free": round(float(ir(daily["不限制"][q], b).mean()), 2),
                "te_pct": round(float(daily[v][q].sub(b, axis=0).std().mean() * np.sqrt(244) * 100), 1),
                "te_free_pct": round(float(daily["不限制"][q].sub(b, axis=0).std().mean() * np.sqrt(244) * 100), 1)}
        res["pass"] = passed(res, SPEC["rule"])
        out["results"][v] = res
        print(v, json.dumps(res, ensure_ascii=False))
    if a.out:
        with open(a.out, "w", encoding="utf-8") as fh:
            json.dump(out, fh, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
