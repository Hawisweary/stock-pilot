#!/usr/bin/env python3
"""D13 验证:因子拥挤的时候,之后 20 个交易日出大亏的机会是不是更高?(只读,不写库)

    cd backend && ../venv-quant/bin/python scripts/crowding_study.py [--staging DIR] [--out x.json]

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
    "name": "crowding_tail", "version": 1,
    "question": "因子拥挤度 ≥ 70 时,前 20% 股票之后 20 个交易日相对全池的收益落进该因子最差 10% 的机会,是不是比平时高?",
    "universe": {"min_listed_days": 244, "drop_amount_frac": 0.2},
    "periods": {"train": ["2016-01-01", "2023-06-30"], "valid": ["2023-07-01", "2025-06-30"], "final": ["2025-07-01", None]},
    "horizon": 20,
    "primary_metric": "tail_rate_diff",
    "rule": {"segments": ["train", "valid"], "threshold": 70, "tail": 0.10, "alpha": 0.05,
             "test": "9 个因子合在一起,按时间分块(12 周)自助抽样 2000 次,单侧 p < 0.05,两段都要过"},
    "seed": 7,
    "variants": {"综合": {"use": "score"}, "只看估值": {"use": "val"}, "只看换手": {"use": "turn"}, "只看同动": {"use": "comove"}},
    "limits": ["拥挤度要 2 年历史才有,训练段实际从 2018 年开始", "验证段只有约 24 个不重叠的 20 日窗口,没过不等于没有",
               "短期动量和反转互为镜像,9 个因子不是 9 份独立证据", "先看综合,单项只作参考"],
}


def forward_excess(close: pd.DataFrame, pool: pd.DataFrame, tops: dict, h: int = 20) -> pd.DataFrame:
    """信号日次日收盘买、再过 h 个交易日收盘卖,前 20% 等权 − 全池等权。日期 × 因子。"""
    c = close.ffill()
    f = (c.shift(-1 - h) / c.shift(-1) - 1).loc[pool.index]
    base = f.where(pool).mean(axis=1)
    return pd.DataFrame({k: f.where(t).mean(axis=1) - base for k, t in tops.items()})


def tail_test(flag: pd.DataFrame, ex: pd.DataFrame, tail: float, block: int = 12, n: int = 2000, seed: int = 7) -> dict:
    """flag:拥挤(1 / 0 / 空);ex:之后的超额。"大亏"= 落进这个因子本段最差 tail。"""
    ok = flag.notna() & ex.notna()
    F, E = flag.where(ok).to_numpy(float), ex.where(ok).to_numpy(float)
    bad = np.where(np.isfinite(E), E <= np.nanquantile(E, tail, axis=0), np.nan)
    a = np.stack([np.nansum(F * bad, 1), np.nansum(F, 1), np.nansum((1 - F) * bad, 1), np.nansum(1 - F, 1)], 1)
    diff = lambda s: s[..., 0] / np.maximum(s[..., 1], 1) - s[..., 2] / np.maximum(s[..., 3], 1)  # noqa: E731
    T, rng = len(a), np.random.default_rng(seed)
    starts = rng.integers(0, T, (n, int(np.ceil(T / block))))
    idx = ((starts[..., None] + np.arange(block)) % T).reshape(n, -1)[:, :T]
    boot = diff(a[idx].sum(axis=1))
    s, crowded, rest = a.sum(axis=0), E[F == 1], E[F == 0]
    return {"weeks": T, "n_crowded": int(s[1]), "n_rest": int(s[3]), "tail_rate_crowded": round(s[0] / max(1, s[1]), 4),
            "tail_rate_rest": round(s[2] / max(1, s[3]), 4), "diff": round(float(diff(s)), 4), "p": round(float((boot <= 0).mean()), 4),
            "mean_crowded_pct": round(float(crowded.mean() * 100), 3) if len(crowded) else None, "mean_rest_pct": round(float(rest.mean() * 100), 3),
            "by_factor": {c: round(float(np.nanmean(bad[F[:, j] == 1, j]) - np.nanmean(bad[F[:, j] == 0, j])), 3)
                          for j, c in enumerate(ex.columns) if (F[:, j] == 1).any() and (F[:, j] == 0).any()}}


def main() -> None:
    from services import factor_crowding as fc

    ap = argparse.ArgumentParser()
    ap.add_argument("--staging")
    ap.add_argument("--out")
    a = ap.parse_args()
    P, rule = SPEC["periods"], SPEC["rule"]
    parts, tops, d = fc.compute(P["train"][0], P["valid"][1], staging=a.staging)
    ex = forward_excess(d["close"], d["pool"], tops, SPEC["horizon"])
    scores = {f: fc.score(x) for f, x in parts.items()}
    days = d["close"].index
    out: dict = {"spec": SPEC, "results": {}}
    for name, v in SPEC["variants"].items():
        s = pd.DataFrame({f: x[v["use"]] for f, x in scores.items()})
        flag = (s >= rule["threshold"]).astype(float).where(s.notna())
        res = {}
        for seg in rule["segments"]:
            lo, hi = P[seg]
            in_seg = days[days <= hi]
            last = in_seg[-(SPEC["horizon"] + 2)]                 # 卖出日也要在本段里
            m = (s.index >= lo) & (s.index <= last) & s.notna().any(axis=1)
            res[seg] = tail_test(flag[m], ex[m], rule["tail"], seed=SPEC["seed"])
        res["pass"] = all(res[g]["diff"] > 0 and res[g]["p"] < rule["alpha"] for g in rule["segments"])
        out["results"][name] = res
        print(name, json.dumps(res, ensure_ascii=False))
    if a.out:
        with open(a.out, "w", encoding="utf-8") as fh:
            json.dump(out, fh, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
