"""同一批策略改一个条件前后逐日配对:共用的模拟、比较。给 forecast_exclude / worst_exclude / delay_cost 三个实验用。只算不写库。"""
from __future__ import annotations

from typing import Callable, Optional

import numpy as np

from scripts import strategy_checkup as ck
from services import strategy_checkup as sc

BOOKS = {k: v for k, v in ck.SPEC["variants"].items() if k != "turtle"}
POOL = "股票池"


class Books:
    """7 个只靠行情的策略 + 整个股票池平均买(每 20 天,扣费)。extra:{名字: (分数, 只数, 调仓间隔)}。"""

    def __init__(self, m: sc.Market, sig: dict, first: int, seed: int, extra: Optional[dict] = None):
        self.m, self.first = m, first
        self.sig = {k: sig[k] for k in BOOKS} | {POOL: np.where(np.isfinite(m.close), 0.0, np.nan)}
        self.plan = {k: (x["n"], x["step"]) for k, x in BOOKS.items()} | {POOL: (None, 20)}
        for k, (s, n, step) in (extra or {}).items():
            self.sig[k], self.plan[k] = s, (n, step)
        self.jitter = {o: np.random.default_rng(seed + o).random(m.close.shape) * 1e-9 for o in (0, 1, 2, 3, 4, 5, 10, 15)}   # 同分的先后固定,前后才可比

    def run(self, k: str, change: Optional[Callable[[np.ndarray], np.ndarray]] = None) -> tuple[np.ndarray, list]:
        """→ (几个开始日平均的每天净收益, 每份的明细)。change:对"分数 + 固定的先后"做的改动。"""
        n, step = self.plan[k]
        out = []
        for o in range(5) if step == 5 else range(0, 20, 5):
            s = self.sig[k] + self.jitter[o]
            out.append(sc.run_book(self.m, change(s) if change else s, n, step, o, self.first, np.random.default_rng(0)))
        return np.nanmean([b["ret"] for b in out], axis=0), out


def compare(a: np.ndarray, b: np.ndarray) -> dict:
    from services.d2_eval import nw_t

    d = (a - b)[np.isfinite(a) & np.isfinite(b)]
    return {"diff_ann_pct": round(float(d.mean() * 24400), 2), "t": round(nw_t(d, 20), 2)}


def cut(x: np.ndarray, q: np.ndarray) -> np.ndarray:
    return np.where(q, x, np.nan)


def blocked_share(days: np.ndarray, start: str, books: list, block: np.ndarray) -> float:
    """原来买的里有多少会被挡掉(%)。"""
    tr = [(t - 1, cs) for b in books for t, cs in b["picks"] if days[t] >= start]
    return round(100 * sum(block[t, cs].sum() for t, cs in tr) / max(1, sum(len(cs) for _, cs in tr)), 1)
