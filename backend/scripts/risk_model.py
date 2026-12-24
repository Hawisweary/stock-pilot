#!/usr/bin/env python3
"""D14:重算多因子风险模型 → data/cache/risk_model/(只读行情库,不写数据库)。每日任务会调。

    cd backend && ../venv-quant/bin/python scripts/risk_model.py [--staging DIR] [--out DIR]
    cd backend && ../venv-quant/bin/python scripts/risk_model.py --check [--staging DIR]     # 只检验预测准不准(用到 2025-06-30),不写文件
"""
import argparse
import json
import os
import sys
import time

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))


def check(staging, start="2018-01-01", end="2025-06-30", step=20, n_port=60, seed=7) -> dict:
    """每 20 天:用当时以前的数据预测随机组合之后 20 天的波动,和实际比。
    bias = 标准化收益的标准差,1 = 正好,>1 = 低估风险。"""
    from services import risk_model as rm

    m = rm.estimate(start, end, staging=staging)
    f, s = m["factors"], m["stocks"]
    spec, ret, cap = (s.pivot(index="date", columns="code", values=c) for c in ("spec", "ret", "cap"))
    by_day = dict(tuple(s.groupby("date")))
    rng, z = np.random.default_rng(seed), {k: [] for k in ("5 只", "15 只", "50 只", "最小市值 30 只", "全市场等权")}
    share = []
    for t in range(rm.COV_DAYS, len(f) - step, step):
        F = rm.ewma_cov(f.iloc[:t])
        v = rm.specific_var(spec.iloc[max(0, t - 250):t], cap.iloc[t - 1])
        day = by_day[f.index[t]].set_index("code")                    # 暴露 = 前一天收盘
        day = day[day["cap"].notna() & v.reindex(day.index).notna()]
        X = rm.exposures(day, list(f.columns))
        fut = ret.iloc[t:t + step].fillna(0)
        pick = {"5 只": [rng.choice(day.index, 5, False) for _ in range(n_port)], "15 只": [rng.choice(day.index, 15, False) for _ in range(n_port)],
                "50 只": [rng.choice(day.index, 50, False) for _ in range(n_port)], "最小市值 30 只": [day["cap"].nsmallest(30).index], "全市场等权": [day.index]}
        for k, ps in pick.items():
            for p in ps:
                w = pd.Series(1 / len(p), index=p)
                d = rm.decompose_risk(w, X.loc[p], F, v)
                sd = d["vol_ann_pct"] / 100 / np.sqrt(244)
                z[k].append((fut[p].mean(axis=1) / sd).to_numpy())
                if k == "15 只":
                    share.append(d["share_pct"])
    bias = {k: round(float(np.concatenate(a).std()), 3) for k, a in z.items()}
    t_abs = (f.mean() / f.std() * np.sqrt(len(f)))[list(rm.STYLES)].round(1).to_dict()
    return {"days": len(f), "r2_mean": round(float(m["r2"].mean()), 3), "bias": bias, "share_15": pd.DataFrame(share).mean().round(1).to_dict(),
            "style_vol_ann_pct": (f[list(rm.STYLES)].std() * np.sqrt(244) * 100).round(1).to_dict(), "style_t": t_abs,
            "mkt_vol_ann_pct": round(float(f[rm.MKT].std() * np.sqrt(244) * 100), 1)}


if __name__ == "__main__":
    from services import risk_model as rm

    ap = argparse.ArgumentParser()
    ap.add_argument("--staging")
    ap.add_argument("--out")
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args()
    t0 = time.time()
    r = check(a.staging) if a.check else rm.refresh(staging=a.staging, path=a.out)
    print(json.dumps({**r, "seconds": round(time.time() - t0)}, ensure_ascii=False))
