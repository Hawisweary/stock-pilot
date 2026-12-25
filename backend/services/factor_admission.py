"""因子准入(D15,阈值 = 决策 13):一批候选因子,逐个问"可疑吗 → 跟谁重复 → 单独有没有用 → 去掉已有的还剩不剩"。

选因子是减法:先按训练段的强弱排队,从最强的开始收;后面的要和已经收下的比。
  可疑   |IC| > 0.3 直接退回查代码;> 0.15 标黄,人工再看
  重复   和已收下的某个因子每日秩相关(绝对值,训练段平均)> 0.7:当成同一个因子
  没用   训练段 IC 的 BH q ≥ 0.10(这一批一起校正),或验证段方向相反 / t ≤ 1.645
  没增量 对市值和已收下的因子回归后,剩下的 IC 训练段 t < 2,或验证段方向相反 / t ≤ 1.645
  收下   都过了
排队、相关、定方向只用训练段;验证段只用来确认。只算不写库。方向由训练段决定(IC 为负就反过来用)。
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

import numpy as np
import pandas as pd
from scipy.stats import norm

from services import d2_eval as de
from services.factor_oos import daily_rank_ic

PATH = Path(__file__).with_name("factor_admission.json")          # 全库结果的快照,scripts/factor_admission.py --snapshot 写
RED, YELLOW, SAME, NEAR = 0.30, 0.15, 0.70, 0.50
Q_MAX, T_VALID, T_RESID = 0.10, 1.645, 2.0
MIN_STOCKS = 500
VERDICTS = ("收下", "重复", "没增量", "没用", "可疑", "数据不够")


def bh(p: pd.Series) -> pd.Series:
    """Benjamini–Hochberg q 值。"""
    o = p.sort_values()
    q = (o * len(o) / np.arange(1, len(o) + 1))[::-1].cummin()[::-1].clip(upper=1)
    return q.reindex(p.index)


def daily_corr(a: pd.DataFrame, b: pd.DataFrame) -> float:
    """两个因子每天秩相关的平均。"""
    return float(daily_rank_ic(a, b, min_n=50).mean())


def corr_matrix(panels: dict[str, pd.DataFrame], dates) -> pd.DataFrame:
    ks, x = list(panels), {k: v.reindex(index=dates) for k, v in panels.items()}
    m = pd.DataFrame(np.eye(len(ks)), index=ks, columns=ks)
    for i, a in enumerate(ks):
        for b in ks[i + 1:]:
            m.loc[a, b] = m.loc[b, a] = daily_corr(x[a], x[b])
    return m


def effective_count(corr: pd.DataFrame) -> float:
    """有效独立因子数 = (Σλ)² / Σλ²:全不相关 = 因子个数,全一样 = 1。"""
    lam = np.clip(np.linalg.eigvalsh(corr.fillna(0).to_numpy()), 0, None)
    return float(lam.sum() ** 2 / (lam ** 2).sum())


def _stat(ic: pd.Series, dates, lag: int) -> dict:
    x = ic.reindex(dates).dropna()
    return {"ic": float(x.mean()) if len(x) else np.nan, "t": de.nw_t(x.to_numpy(), lag), "n": len(x)}


def _confirmed(train: dict, valid: dict) -> bool:
    return bool(np.sign(train["ic"]) == np.sign(valid["ic"]) and abs(valid["t"]) > T_VALID)


def judge(panels: dict[str, pd.DataFrame], fwd: pd.DataFrame, train, valid, lag: int, *, size: Optional[pd.DataFrame] = None,
          admitted: Optional[dict[str, pd.DataFrame]] = None, min_stocks: int = MIN_STOCKS) -> dict:
    """panels / fwd:信号日 × 代码;train / valid:两段的信号日;lag:重叠标签的 Newey-West 阶数。

    size:市值(回归时一起去掉);admitted:库里已经收下的因子(评新因子时给);min_stocks:每天至少要有几只(美股标普 500 用 300)。→ {因子: 结果},按评的先后排。
    """
    kept = dict(admitted or {})
    ic = {k: daily_rank_ic(x, fwd) for k, x in panels.items()}
    st = {k: {"train": _stat(s, train, lag), "valid": _stat(s, valid, lag)} for k, s in ic.items()}
    cover = {k: int(x.reindex(index=train).notna().sum(axis=1).median()) if len(train) else 0 for k, x in panels.items()}
    ready = [k for k in panels if cover[k] >= min_stocks and st[k]["train"]["t"] == st[k]["train"]["t"] and st[k]["valid"]["t"] == st[k]["valid"]["t"]]
    q = bh(pd.Series({k: 2 * norm.sf(abs(st[k]["train"]["t"])) for k in ready}, dtype=float))
    out: dict[str, dict] = {}
    for k in sorted(ready, key=lambda k: -abs(st[k]["train"]["t"])):
        a, b = st[k]["train"], st[k]["valid"]
        r = {"train": a, "valid": b, "q": float(q[k]), "direction": int(np.sign(a["ic"])) or 1, "coverage": cover[k],
             "flag": "黄" if YELLOW < abs(a["ic"]) <= RED else "", "nearest": None, "nearest_corr": None, "resid": None}
        x = panels[k].reindex(index=train)
        cs = {j: daily_corr(x, y.reindex(index=train)) for j, y in kept.items()}
        if cs:
            r["nearest"] = max(cs, key=lambda j: abs(cs[j]))
            r["nearest_corr"] = cs[r["nearest"]]
        near = abs(r["nearest_corr"] or 0)
        if abs(a["ic"]) > RED:
            r["verdict"] = "可疑"
        elif near > SAME:
            r["verdict"] = "重复"
        elif not (r["q"] < Q_MAX and _confirmed(a, b)):
            r["verdict"] = "没用"
        else:
            base = {**({"市值": size} if size is not None else {}), **kept}
            ds = list(train) + list(valid)
            res = de.residualize(panels[k].reindex(index=ds), {n: v.reindex(index=ds) for n, v in base.items()}) if base else panels[k]
            ric = daily_rank_ic(res, fwd) if len(res) else pd.Series(dtype=float)
            r["resid"] = {"train": _stat(ric, train, lag), "valid": _stat(ric, valid, lag)}
            ra, rb = r["resid"]["train"], r["resid"]["valid"]
            ok = abs(ra["t"]) >= T_RESID and np.sign(ra["ic"]) == r["direction"] and _confirmed(ra, rb)
            r["verdict"] = "收下" if ok else "没增量"
            if ok:
                kept[k] = panels[k]
        out[k] = r
    for k in panels:
        if k not in out:
            out[k] = {**st[k], "coverage": cover[k], "verdict": "数据不够"}
    return out


def profile(x: pd.DataFrame, fwd: dict[int, pd.DataFrame], dates, direction: int, step: int, cost_bps: float = 30.0, year: int = 244) -> dict:
    """体检里给人看的几项(不参与判定):几个期限的 IC、逐年、五档收益和单调性、最好一档的换手和扣费超额。"""
    x = x.reindex(index=dates) * direction
    out: dict = {"ic_by_horizon": {h: round(float(daily_rank_ic(x, f).mean()), 4) for h, f in fwd.items()}}
    f = fwd[20].reindex(index=dates)
    ic = daily_rank_ic(x, f)
    out["ic_by_year"] = {y: round(float(g.mean()), 4) for y, g in ic.groupby(ic.index.astype(str).str[:4])}
    ok = x.notna() & f.notna()
    tier = np.ceil(x.where(ok).rank(axis=1, pct=True) * 5)
    ex = f.where(ok).sub(f.where(ok).mean(axis=1), axis=0)
    g = [float(ex.where(tier == i).mean(axis=1).mean()) for i in range(1, 6)]
    out["quintile_ann_pct"] = [round(v * year / 20 * 100, 1) for v in g]
    out["monotonicity"] = round(float(pd.Series(g).rank().corr(pd.Series(range(5)))), 2)
    k = max(1, round(20 / step))                                   # 隔 20 个交易日看一次名单换了多少
    top = [set(r.index[r == 5]) for _, r in tier.iloc[::k].iterrows()]
    tv = [1 - len(a & b) / len(b) for a, b in zip(top, top[1:]) if a and b]
    out["top_turnover"] = round(float(np.mean(tv)), 2) if tv else None
    if tv:
        out["top_net_ann_pct"] = round(out["quintile_ann_pct"][-1] - out["top_turnover"] * cost_bps / 1e4 * year / 20 * 100, 1)
    return out


def random_ic_sd(mask: pd.DataFrame, fwd: pd.DataFrame, n: int = 100, seed: int = 7) -> float:
    """同样遮罩的随机因子,平均 IC 的标准差:真因子的 IC 是它的几倍。"""
    rng = np.random.default_rng(seed)
    return float(np.std([daily_rank_ic(pd.DataFrame(rng.standard_normal(mask.shape), mask.index, mask.columns).where(mask), fwd).mean()
                         for _ in range(n)]))
