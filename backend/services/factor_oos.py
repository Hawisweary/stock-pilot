"""因子挖掘 / 合成的样本外检验工具(P16 改法 4–5)。

- 时间切段:前段挑选 / 定权重,后段(默认后 30%)检验,中间空出 forward_days + IC_ENTRY_LAG 个交易日,
  保证挑选段最后一天的前瞻收益标签不跨进检验段
- 逐日截面 Rank IC(向量化)、NW t / 有效样本(复用 ic_engine.ic_significance)
- 多次试验的选择偏差:N 个全无效公式里最好那个的 t 期望(Bailey–López de Prado 近似),DSR 只作参考
- 截面标准化:合成前每个因子按日 z-score,免得量纲大的因子(如 RSI 0–100)主导
"""
from __future__ import annotations

import math
from typing import Dict, Iterable, List, Optional, Tuple

import numpy as np
import pandas as pd

EULER_GAMMA = 0.5772156649
TEST_FRAC = 0.3


def entry_lag() -> int:
    import config

    return int(getattr(config, "IC_ENTRY_LAG", 1))


def split_dates(dates: Iterable, forward_days: int, test_frac: float = TEST_FRAC,
                lag: Optional[int] = None) -> Tuple[list, list]:
    """按时间切成 (挑选段, 检验段)。dates 须是有完整前瞻收益的信号日,升序。"""
    d = sorted(dates)
    gap = int(forward_days) + (entry_lag() if lag is None else int(lag))
    n_test = int(round(len(d) * test_frac))
    if n_test <= 0 or len(d) - n_test - gap <= 0:
        return d, []
    return d[: len(d) - n_test - gap], d[len(d) - n_test:]


def daily_rank_ic(signal: pd.DataFrame, fwd: pd.DataFrame, min_n: int = 30) -> pd.Series:
    """逐日截面 Spearman(日期 × 代码),只算两边都有值、且 ≥ min_n 只的日子。"""
    s, f = signal.align(fwd, join="inner")
    m = s.notna() & f.notna()
    rs = s.where(m).rank(axis=1)
    rf = f.where(m).rank(axis=1)
    rs = rs.sub(rs.mean(axis=1), axis=0)
    rf = rf.sub(rf.mean(axis=1), axis=0)
    den = np.sqrt((rs ** 2).sum(axis=1) * (rf ** 2).sum(axis=1))
    ic = (rs * rf).sum(axis=1) / den.replace(0, np.nan)
    return ic[m.sum(axis=1) >= min_n].dropna().sort_index()


def ic_stats(ic: pd.Series | List[float], forward_days: int) -> dict:
    from services.ic_engine import ic_significance

    xs = [float(x) for x in (ic.tolist() if isinstance(ic, pd.Series) else ic)]
    out = {"mean_ic": round(float(np.mean(xs)), 4) if xs else None, "n": len(xs)}
    out.update(ic_significance(xs, forward_days))
    return out


def expected_max_t(n_trials: int) -> float:
    """N 个独立的全无效试验里最大 t 的期望(标准正态极值,Bailey–López de Prado 2014)。"""
    if n_trials < 2:
        return 0.0
    from scipy.stats import norm

    return float((1 - EULER_GAMMA) * norm.ppf(1 - 1 / n_trials)
                 + EULER_GAMMA * norm.ppf(1 - 1 / (n_trials * math.e)))


def deflate(best_t: float, trial_ts: List[float]) -> dict:
    """best_t 扣掉选择偏差:t − E[max t](按 N 个无效试验);DSR 近似 = Φ(t − std(试验 t) × E[max Z])(参考)。"""
    from scipy.stats import norm

    ts = [t for t in trial_ts if t is not None and t == t]
    n = len(ts)
    emax = expected_max_t(n)
    sd = float(np.std(ts, ddof=1)) if n > 1 else 1.0
    return {
        "n_trials": n,
        "expected_max_t_null": round(emax, 2),
        "t_minus_expected_max": round(abs(best_t) - emax, 2) if best_t == best_t else None,
        "dsr_ref": round(float(norm.cdf(abs(best_t) - sd * emax)), 3) if best_t == best_t else None,
        "trial_t_std": round(sd, 2),
    }


def zscore_cs(df: pd.DataFrame) -> pd.DataFrame:
    """按行(日期)截面 z-score;某天标准差为 0 时那天全为 0。"""
    mu = df.mean(axis=1)
    sd = df.std(axis=1, ddof=0).replace(0, np.nan)
    return df.sub(mu, axis=0).div(sd, axis=0).where(df.notna())


def zscore_values(vals: Dict, ) -> Dict:
    """单日截面 {key: value} → z-score;标准差 0 时全 0。"""
    if not vals:
        return {}
    a = np.array(list(vals.values()), float)
    sd = a.std()
    if not sd > 0:
        return {k: 0.0 for k in vals}
    mu = a.mean()
    return {k: (float(v) - mu) / sd for k, v in vals.items()}


def combine(panels: Dict[str, pd.DataFrame], weights: Dict[str, float]) -> pd.DataFrame:
    """Σ w·z / Σ|w|(只算有值的因子),z 为按日截面标准化后的因子。"""
    num = den = None
    for fid, w in weights.items():
        z = zscore_cs(panels[fid])
        has = z.notna()
        term = z.fillna(0) * w
        wt = has * abs(w)
        num = term if num is None else num.add(term, fill_value=0)
        den = wt if den is None else den.add(wt, fill_value=0)
    return num / den.replace(0, np.nan)


def factor_panels(factor_ids: List[str], forward_days: int, max_dates: Optional[int] = None
                  ) -> Tuple[Dict[str, pd.DataFrame], pd.DataFrame]:
    """因子值面板 {fid: 日期 × 代码} + 前瞻收益面板,来自 ic_engine.build_factor_cross_sections(同 IC 分析口径)。"""
    from services.ic_engine import build_factor_cross_sections

    panels: Dict[str, pd.DataFrame] = {}
    rets: Dict[str, Dict[str, float]] = {}
    for fid in factor_ids:
        sections, _ = build_factor_cross_sections(fid, forward_days=forward_days, max_dates=max_dates)
        vals: Dict[str, Dict[str, float]] = {}
        for sec in sections:
            dv = vals.setdefault(sec["date"], {})
            dr = rets.setdefault(sec["date"], {})
            for p in sec["pairs"]:
                dv[p["code"]] = p["factor"]
                dr[p["code"]] = p["ret"]
        panels[fid] = pd.DataFrame.from_dict(vals, orient="index").sort_index()
    fwd = pd.DataFrame.from_dict(rets, orient="index").sort_index()
    return panels, fwd


def ic_ir_weights_oos(factor_ids: List[str], forward_days: int = 20, test_frac: float = TEST_FRAC,
                      max_dates: Optional[int] = 750, panels=None, fwd=None) -> dict:
    """IC_IR 权重只用检验段之前的数据定(带符号:IR 为负的因子反向用),在检验段上和等权比。

    返回 {weights, fit_start, fit_end, test_start, test_end, per_factor, test: {ic_ir, equal}} 或 {error}。"""
    if panels is None or fwd is None:
        panels, fwd = factor_panels(factor_ids, forward_days, max_dates=max_dates)
    dates = sorted(set().union(*[set(p.index) for p in panels.values()]) & set(fwd.index))
    fit, test = split_dates(dates, forward_days, test_frac)
    if len(fit) < 20:
        return {"error": f"样本不足:定权重段只有 {len(fit)} 个日期"}
    per, weights = {}, {}
    for fid in factor_ids:
        ic = daily_rank_ic(panels[fid].reindex(fit), fwd.reindex(fit))
        sd = float(ic.std(ddof=1)) if len(ic) > 1 else 0.0
        ir = float(ic.mean()) / sd if sd > 0 else 0.0
        per[fid] = {"fit_mean_ic": round(float(ic.mean()), 4) if len(ic) else None, "fit_ir": round(ir, 3)}
        weights[fid] = ir
    tot = sum(abs(w) for w in weights.values())
    if not tot > 0:
        weights = {f: 1.0 / len(factor_ids) for f in factor_ids}
    else:
        weights = {f: w / tot for f, w in weights.items()}
    out = {
        "weights": {k: round(v, 4) for k, v in weights.items()},
        "fit_start": fit[0], "fit_end": fit[-1],
        "test_start": test[0] if test else None, "test_end": test[-1] if test else None,
        "per_factor": per,
        "rule": "权重 = 定权重段 IR(带符号)/ Σ|IR|;合成前每个因子按日截面 z-score",
    }
    if test:
        tp = {f: p.reindex(test) for f, p in panels.items()}
        tf = fwd.reindex(test)
        eq = {f: 1.0 / len(factor_ids) for f in factor_ids}
        out["test"] = {
            "ic_ir": ic_stats(daily_rank_ic(combine(tp, weights), tf), forward_days),
            "equal": ic_stats(daily_rank_ic(combine(tp, eq), tf), forward_days),
        }
    else:
        out["test"] = None
        out["test_note"] = "日期不够切出检验段"
    return out


def walk_forward_weights(ic_by_factor: Dict[str, pd.Series], calendar: Iterable, method: str,
                         forward_days: int = 20, lag: Optional[int] = None,
                         min_obs: int = 20, window: int = 30) -> pd.DataFrame:
    """逐日滚动定权(日期 × 因子),无前视:d 日的权重只用信号日 t 的 IC,且 t 在交易日历上至少早 d
    forward_days + lag 天(那时 t 的前瞻收益标签已经实现)。

    method = ic_ir:扩展窗口(从头到 t)IR,至少 min_obs 个 IC;rolling_optimal:最近 window 期 IR(至少 5 个)。
    权重 = IR(带符号)/ Σ|IR|;任一因子还没有足够历史的日子整行为 NaN(调用方不写值)。"""
    gap = int(forward_days) + (entry_lag() if lag is None else int(lag))
    cal = pd.Index(sorted(set(calendar)))
    irs = {}
    for f, ic in ic_by_factor.items():
        s = pd.Series(ic, dtype=float).reindex(cal)
        r = s.rolling(window, min_periods=min(5, window)) if method == "rolling_optimal" \
            else s.expanding(min_periods=min_obs)
        irs[f] = (r.mean() / r.std()).shift(gap)
    df = pd.DataFrame(irs, index=cal)
    tot = df.abs().sum(axis=1)
    w = df.div(tot.replace(0, np.nan), axis=0)
    return w.where(df.notna().all(axis=1))
