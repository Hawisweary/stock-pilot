"""回测过拟合统计(D29.1):参数扫描挑出的最优组,是真的好,还是从很多组里碰巧挑出来的。

- Deflated Sharpe(Bailey & López de Prado 2014):按试验数、各组夏普的方差、最优组收益的偏度 / 峰度和长度,
  算"最优夏普超过 N 个无效试验的期望最大夏普"的概率。
- 有效试验数:参数相近的组收益高度相关,不算独立试验。N_eff = ρ̄ + (1 − ρ̄)·N(López de Prado 2018,ρ̄ 为平均两两相关)。
- PBO(Bailey, Borwein, López de Prado, Zhu 2017,组合对称交叉验证 CSCV):日收益切 S 块,取一半块作样本内、
  另一半作样本外,遍历所有 C(S, S/2) 种分法;样本内夏普最高的那组在样本外的相对名次落到中位数以下的比例。
- 参数平台得分:最优格子周围(网格上各维相差不超过一格)的平均夏普 ÷ 最优夏普;孤峰说明是过拟合。
- 概率夏普 PSR:单条收益序列的夏普大于 0 的概率(滚动回测只有一组参数时用)。

全部是纯函数,输入日收益,不读数据库。夏普在函数内部按日(不年化)计算,输出时另给年化值。
"""
from __future__ import annotations

import itertools
import math
from typing import Dict, List, Optional, Sequence

import numpy as np

EULER_GAMMA = 0.5772156649015329
MIN_TRIALS_PBO = 10
MIN_DAYS_PBO = 200
MIN_DAYS_DSR = 60
PBO_BLOCKS = 16
DSR_PASS = 0.95
PBO_WARN = 0.5


def _norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _norm_ppf(p: float) -> float:
    from scipy.stats import norm

    return float(norm.ppf(p))


def returns_from_values(values: Sequence[float]) -> np.ndarray:
    """净值序列 → 日收益(第一天无收益)。"""
    v = np.asarray(values, float)
    if len(v) < 2:
        return np.array([])
    prev = v[:-1]
    with np.errstate(divide="ignore", invalid="ignore"):
        r = np.where(prev > 0, v[1:] / prev - 1.0, 0.0)
    return np.nan_to_num(r)


def returns_matrix(runs: Sequence[Sequence[dict]]) -> tuple[np.ndarray, List[str]]:
    """多条 daily_values([{date, value}])→ 日收益矩阵 T × N,只保留所有组都有的日期。"""
    if not runs:
        return np.zeros((0, 0)), []
    common = None
    for dv in runs:
        ds = {d["date"] for d in dv}
        common = ds if common is None else common & ds
    dates = sorted(common or [])
    cols = []
    for dv in runs:
        m = {d["date"]: d["value"] for d in dv}
        cols.append(returns_from_values([m[d] for d in dates]))
    return (np.column_stack(cols) if cols and len(dates) > 1 else np.zeros((0, len(runs)))), dates[1:]


def sharpe(r: np.ndarray) -> float:
    """按日夏普(不年化);标准差为 0 时返回 0。"""
    r = np.asarray(r, float)
    if len(r) < 2:
        return 0.0
    sd = r.std(ddof=1)
    return float(r.mean() / sd) if sd > 0 else 0.0


def _moments(r: np.ndarray) -> tuple[float, float]:
    """偏度、峰度(非超额,正态 = 3)。"""
    r = np.asarray(r, float)
    sd = r.std()
    if not sd > 0:
        return 0.0, 3.0
    z = (r - r.mean()) / sd
    return float((z ** 3).mean()), float((z ** 4).mean())


def psr(r: np.ndarray, sr_benchmark: float = 0.0) -> Optional[float]:
    """概率夏普:真实(按日)夏普大于 sr_benchmark 的概率,考虑偏度、峰度和长度。"""
    r = np.asarray(r, float)
    t = len(r)
    if t < 3:
        return None
    sr = sharpe(r)
    skew, kurt = _moments(r)
    den = 1.0 - skew * sr + (kurt - 1.0) / 4.0 * sr * sr
    if not den > 0:
        return None
    return _norm_cdf((sr - sr_benchmark) * math.sqrt(t - 1) / math.sqrt(den))


def effective_trials(R: np.ndarray) -> float:
    """N_eff = ρ̄ + (1 − ρ̄)·N,ρ̄ 为各组日收益的平均两两相关(负值按 0);常数列不参与相关。"""
    n = R.shape[1]
    if n <= 1:
        return float(n)
    sd = R.std(axis=0)
    ok = sd > 0
    if ok.sum() <= 1:
        return 1.0
    c = np.corrcoef(R[:, ok], rowvar=False)
    k = c.shape[0]
    rho = float((c.sum() - k) / (k * (k - 1)))
    rho = min(max(rho, 0.0), 1.0)
    return max(1.0, min(float(n), rho + (1.0 - rho) * n))


def expected_max_sharpe(n_trials: float, sr_var: float) -> float:
    """N 个夏普为 0 的独立试验里,最大夏普的期望(按日);n_trials ≤ 1 时为 0。"""
    if n_trials <= 1 or not sr_var > 0:
        return 0.0
    n = float(n_trials)
    return math.sqrt(sr_var) * ((1 - EULER_GAMMA) * _norm_ppf(1 - 1 / n) + EULER_GAMMA * _norm_ppf(1 - 1 / (n * math.e)))


def deflated_sharpe(R: np.ndarray, best: int, n_trials: Optional[float] = None) -> dict:
    """最优组(列 best)的 DSR;n_trials 默认用有效试验数。"""
    srs = np.array([sharpe(R[:, j]) for j in range(R.shape[1])])
    n_eff = effective_trials(R) if n_trials is None else float(n_trials)
    sr0 = expected_max_sharpe(n_eff, float(srs.var(ddof=1)) if len(srs) > 1 else 0.0)
    p = psr(R[:, best], sr0)
    return {
        "dsr": None if p is None else round(p, 3),
        "sr0_annual": round(sr0 * math.sqrt(252), 2),
        "best_sharpe_annual": round(float(srs[best]) * math.sqrt(252), 2),
        "n_trials": int(R.shape[1]),
        "n_eff": round(n_eff, 1),
    }


def pbo_cscv(R: np.ndarray, blocks: int = PBO_BLOCKS, max_combos: int = 20000, seed: int = 7) -> dict:
    """组合对称交叉验证。R: T × N 日收益。返回 PBO、样本外名次中位数、样本内最优在样本外亏钱的比例。

    块数取偶数;组合数超过 max_combos 时固定种子随机抽样。夏普用每块的收益和、平方和合成,不重复切片。
    """
    t, n = R.shape
    s = blocks - blocks % 2
    edges = np.linspace(0, t, s + 1).astype(int)
    sums = np.array([R[edges[i]:edges[i + 1]].sum(axis=0) for i in range(s)])          # s × n
    sqs = np.array([(R[edges[i]:edges[i + 1]] ** 2).sum(axis=0) for i in range(s)])
    cnt = np.diff(edges).astype(float)
    combos = list(itertools.combinations(range(s), s // 2))
    if len(combos) > max_combos:
        rng = np.random.default_rng(seed)
        combos = [combos[i] for i in rng.choice(len(combos), max_combos, replace=False)]
    full = np.ones(s, bool)

    def _sr(mask):
        k = cnt[mask].sum()
        m = sums[mask].sum(axis=0) / k
        var = (sqs[mask].sum(axis=0) - k * m * m) / max(k - 1, 1)
        sd = np.sqrt(np.clip(var, 0, None))
        return np.where(sd > 0, m / np.where(sd > 0, sd, 1), 0.0), m

    logits, ranks, oos_loss = [], [], 0
    for c in combos:
        ins = np.zeros(s, bool)
        ins[list(c)] = True
        sr_in, _ = _sr(ins)
        sr_out, m_out = _sr(full & ~ins)
        b = int(np.argmax(sr_in))
        rank = float((sr_out < sr_out[b]).sum() + 0.5 * ((sr_out == sr_out[b]).sum() - 1) + 1)  # 1..n,并列取中
        w = rank / (n + 1)
        logits.append(math.log(w / (1 - w)))
        ranks.append(w)
        oos_loss += int(m_out[b] <= 0)
    logits = np.array(logits)
    return {
        "pbo": round(float((logits < 0).mean() + 0.5 * (logits == 0).mean()), 3),  # 正好在中位数的算一半
        "oos_rank_median": round(float(np.median(ranks)), 3),
        "best_is_oos_loss_rate": round(oos_loss / len(combos), 3),
        "blocks": s,
        "combos": len(combos),
    }


def plateau_score(grid: Dict[tuple, float], axes: Sequence[Sequence]) -> Optional[dict]:
    """grid: {参数元组: 夏普};axes: 每个参数的取值(有序)。最优格子邻居(各维相差 ≤ 1 格)平均夏普 ÷ 最优夏普。"""
    if not grid:
        return None
    best = max(grid, key=grid.get)
    best_sr = grid[best]
    idx = [list(a).index(v) for a, v in zip(axes, best)]
    nb = []
    for off in itertools.product(*[(-1, 0, 1)] * len(axes)):
        if not any(off):
            continue
        j = [i + o for i, o in zip(idx, off)]
        if any(k < 0 or k >= len(a) for k, a in zip(j, axes)):
            continue
        key = tuple(a[k] for a, k in zip(axes, j))
        if key in grid:
            nb.append(grid[key])
    if not nb:
        return None
    mean_nb = float(np.mean(nb))
    return {
        "score": round(mean_nb / best_sr, 2) if best_sr > 0 else None,
        "neighbors": len(nb),
        "neighbor_sharpe_mean": round(mean_nb, 2),
        "best_sharpe": round(best_sr, 2),
    }


def distinct_columns(R: np.ndarray, best: int) -> tuple[np.ndarray, int]:
    """合并收益完全相同的列(不同参数选出同一批股票,是同一个策略);返回去重后的矩阵和最优列的新下标。"""
    keys = [np.round(R[:, j], 12).tobytes() for j in range(R.shape[1])]
    first: dict = {}
    keep = []
    for j, k in enumerate(keys):
        if k not in first:
            first[k] = len(keep)
            keep.append(j)
    return R[:, keep], first[keys[best]]


def scan_overfit(R: np.ndarray, best: int, grid: Optional[Dict[tuple, float]] = None,
                 axes: Optional[Sequence[Sequence]] = None) -> dict:
    """参数扫描的过拟合汇总。数据不够时对应项为 None 并在 notes 里说明;warn 为 True 时页面标黄。"""
    t, n_all = R.shape
    R, best = distinct_columns(R, best)
    n = R.shape[1]
    out: dict = {"days": int(t), "trials": int(n_all), "distinct": int(n), "dsr": None, "pbo": None, "plateau": None, "notes": []}
    if n < n_all:
        out["notes"].append(f"{n_all} 组参数里只有 {n} 组结果互不相同(其余选出的股票完全一样),按 {n} 组算")
    if n < 2:
        out["notes"].append("只有 1 组不同的结果,没有选择偏差可言")
        return out
    if t >= MIN_DAYS_DSR:
        out["dsr"] = deflated_sharpe(R, best)
    else:
        out["notes"].append(f"天数 {t} < {MIN_DAYS_DSR},不算 DSR")
    if n >= MIN_TRIALS_PBO and t >= MIN_DAYS_PBO:
        out["pbo"] = pbo_cscv(R)
    else:
        out["notes"].append(f"PBO 要求至少 {MIN_TRIALS_PBO} 组不同的结果、{MIN_DAYS_PBO} 个交易日(现在 {n} 组、{t} 天);请改用更长区间或更多参数")
    if grid and axes:
        out["plateau"] = plateau_score(grid, axes)
    d = (out["dsr"] or {}).get("dsr")
    p = (out["pbo"] or {}).get("pbo")
    out["warn"] = bool((d is not None and d < DSR_PASS) or (p is not None and p > PBO_WARN))
    if out["warn"]:
        out["notes"].append("最优参数很可能是从多组里挑出来的:" +
                            "、".join(x for x in (f"DSR {d} < {DSR_PASS}" if d is not None and d < DSR_PASS else "",
                                                  f"PBO {p} > {PBO_WARN}" if p is not None and p > PBO_WARN else "") if x))
    return out
