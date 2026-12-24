#!/usr/bin/env python3
"""D12 按公告日的财务因子:成长、质量能不能选股?(只读,不写库)

    cd backend && ../venv-quant/bin/python scripts/fin_factors_study.py [--staging DIR] [--out x.json]

规则在看结果之前登记(SPEC)。只读到 2025-06-30,最终检验段(2025-07 起)不碰。--staging:库里没有财报 / 历史名称时(开发机)用下载目录。
"""
from __future__ import annotations

import argparse
import json
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from services import fin_factors as ff  # noqa: E402

SPEC = {
    "name": "fin_factors", "version": 1,
    "question": "只用当天已公布的财报算出来的成长、质量因子,能不能预测之后 20 个交易日的股票排名?扣掉常见因子后还剩不剩?",
    "universe": {"min_listed_days": 244, "drop_amount_frac": 0.2},
    "periods": {"train": ["2016-06-01", "2023-06-30"], "valid": ["2023-07-01", "2025-06-30"], "final": ["2025-07-01", None]},
    "horizon": 20,
    "primary_metric": "resid_ic_t",
    "rule": {"q": 0.10, "t_valid": 1.645, "test": "每 20 个交易日一个信号日,Rank IC 的 NW t(滞后 1)。残差 = 对市值、21 日反转、12-1 月动量、3 个月换手、行业内市盈率倒数、亏损哑变量回归后剩下的。"
             "通过 = 训练段残差 IC 为正且 BH 校正后 q < 0.10(12 个一起),验证段残差 IC 的 t > 1.645"},
    "seed": 7,
    "variants": {**{k: {"factor": k} for k in ff.FACTORS}, "成长合成": {"mean_z": list(ff.GROWTH)}, "质量合成": {"mean_z": list(ff.QUALITY)}},
    "limits": ["验证段只有约 24 个信号日", "方向按常识先定好(越大越好),反过来显著不算通过", "五档收益是等权、没扣费用,只作参考",
               "质量合成和 12/10 的 quality_eq 成分不同,不能直接比"],
}


def bh(p: pd.Series) -> pd.Series:
    """Benjamini–Hochberg q 值。"""
    o = p.sort_values()
    q = (o * len(o) / np.arange(1, len(o) + 1))[::-1].cummin()[::-1].clip(upper=1)
    return q.reindex(p.index)


def quintiles(x: pd.DataFrame, fwd: pd.DataFrame) -> list:
    """五档之后 20 日相对全池的平均超额(%),从低到高。"""
    ok = x.notna() & fwd.notna()
    r, f = x.where(ok).rank(axis=1, pct=True), fwd.where(ok)
    f = f.sub(f.mean(axis=1), axis=0)
    return [round(float(f.where((r > i / 5) & (r <= (i + 1) / 5)).mean(axis=1).mean() * 100), 3) for i in range(5)]


def main() -> None:
    from scipy.stats import norm

    from services import d2_eval as de
    from services.study_inputs import load

    ap = argparse.ArgumentParser()
    ap.add_argument("--staging")
    ap.add_argument("--out")
    a = ap.parse_args()
    P, h = SPEC["periods"], SPEC["horizon"]
    s = load(P["train"][0], P["valid"][1], step=h, basic=("total_mv", "turnover_rate", "pe_ttm", "pb"), staging=a.staging, tail_days=0)
    v = ff.load_versions(staging=a.staging)
    v = v[v["known_date"] <= P["valid"][1]]
    v["ts_code"] = v["ts_code"].str[:6]
    e = ff.compute(v.drop_duplicates(["ts_code", "end_date", "known_date"], keep="last"))
    dates = pd.DatetimeIndex(s.dates)
    raw = {k: x.set_axis(s.dates, axis=0) for k, x in ff.panels(e, dates, s.close.columns).items()}
    z = {k: s.clean(x) for k, x in raw.items()}
    sig = {**z, "成长合成": ff.composite(z, ff.GROWTH), "质量合成": ff.composite(z, ff.QUALITY, 3)}
    base, extra = de.baseline_factors(s.close, s.basic, s.industry, s.dates)
    fwd = de.forward_returns(s.close, h, 1).reindex(index=s.dates)
    # 前瞻收益要整段落在本段里
    days = list(s.close.index)
    seg = {g: [d for d in s.dates if lo <= d and days.index(d) + h + 1 < len(days) and days[days.index(d) + h + 1] <= hi] for g, (lo, hi) in P.items() if hi}
    out: dict = {"spec": SPEC, "meta": s.meta, "results": {k: {} for k in sig}}
    for k, x in sig.items():
        ic, rs = de.rank_ic_series(x, fwd), de.residualize(x, base, extra)
        ric = de.rank_ic_series(rs, fwd)
        for g, ds in seg.items():
            i, r = ic.reindex(ds).dropna(), ric.reindex(ds).dropna()
            out["results"][k][g] = {"n": len(i), "coverage": int(x.loc[ds].notna().sum(axis=1).median()), "ic": round(float(i.mean()), 4), "ic_t": round(de.nw_t(i, 1), 2),
                                    "resid_ic": round(float(r.mean()), 4), "resid_ic_t": round(de.nw_t(r, 1), 2), "quintile_excess_pct": quintiles(x.loc[ds], fwd.loc[ds])}
    q = bh(pd.Series({k: float(norm.sf(r["train"]["resid_ic_t"])) for k, r in out["results"].items()}))
    for k, r in out["results"].items():
        r["train"]["q"] = round(float(q[k]), 4)
        r["pass"] = bool(q[k] < SPEC["rule"]["q"] and r["train"]["resid_ic"] > 0 and r["valid"]["resid_ic_t"] > SPEC["rule"]["t_valid"])
        print(ff.FACTORS.get(k, k), json.dumps(r, ensure_ascii=False))
    if a.out:
        with open(a.out, "w", encoding="utf-8") as fh:
            json.dump(out, fh, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
