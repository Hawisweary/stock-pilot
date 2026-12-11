"""D29.2 蒙特卡洛:对策略日收益做平稳块自助法(Politis & Romano 1994),保留波动聚集。

块长服从几何分布(平均 mean_block 天),从随机位置开始、循环取数。固定随机种子,结果可复现。
输出最终收益分位、最大回撤分位、"破产"概率(净值跌破初始一半的路径占比),以及净值分位带(画图用)。
"""
from __future__ import annotations

from typing import Optional, Sequence

import numpy as np

MIN_DAYS = 60


def stationary_bootstrap_idx(n: int, paths: int, mean_block: float, rng: np.random.Generator) -> np.ndarray:
    """paths × n 的下标矩阵。每一步以 1/mean_block 的概率跳到新的随机起点,否则接着上一个下标 +1(循环)。"""
    p = 1.0 / max(1.0, mean_block)
    idx = np.empty((paths, n), dtype=np.int64)
    idx[:, 0] = rng.integers(0, n, paths)
    jump = rng.random((paths, n)) < p
    starts = rng.integers(0, n, (paths, n))
    for t in range(1, n):
        idx[:, t] = np.where(jump[:, t], starts[:, t], (idx[:, t - 1] + 1) % n)
    return idx


def monte_carlo(returns: Sequence[float], paths: int = 1000, mean_block: float = 20, seed: int = 7,
                ruin_level: float = 0.5, band_points: int = 60) -> Optional[dict]:
    r = np.asarray([x for x in returns if x == x], dtype=float)
    n = len(r)
    if n < MIN_DAYS:
        return None
    rng = np.random.default_rng(seed)
    sim = r[stationary_bootstrap_idx(n, paths, mean_block, rng)]
    nav = np.cumprod(1 + sim, axis=1)
    final = nav[:, -1] - 1
    peak = np.maximum.accumulate(nav, axis=1)
    mdd = (nav / peak - 1).min(axis=1)
    ruin = (nav.min(axis=1) < ruin_level).mean()
    step = max(1, n // band_points)
    cols = list(range(step - 1, n, step))
    if cols[-1] != n - 1:
        cols.append(n - 1)
    band = {f"p{q}": np.round(np.percentile(nav[:, cols], q, axis=0), 4).tolist() for q in (5, 25, 50, 75, 95)}
    actual = float(np.prod(1 + r) - 1)
    return {
        "paths": paths, "mean_block": mean_block, "seed": seed, "days": n,
        "final_return_pct": {f"p{q}": round(float(np.percentile(final, q)) * 100, 2) for q in (5, 50, 95)},
        "max_drawdown_pct": {"p50": round(float(np.percentile(mdd, 50)) * 100, 2),
                             "p95": round(float(np.percentile(mdd, 5)) * 100, 2)},
        "ruin_prob": round(float(ruin), 4),
        "ruin_level": ruin_level,
        "actual_return_pct": round(actual * 100, 2),
        "actual_rank": round(float((final < actual).mean()), 3),
        "band": {"day_index": cols, **band},
        "note": "平稳块自助法重排历史日收益,只反映这段历史收益的波动和顺序风险,不代表未来分布",
    }
