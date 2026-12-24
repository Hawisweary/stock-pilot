"""回测股票池按指数"当时的成分"取(P10,2026-12-08)。

以前回测股票池是全市场(stocks 表 is_active=1 + 窗口内退市的)。选"沪深 300 / 中证 500 / 中证 800 / 中证 1000"时,
如果用现在的成分去回测过去,等于事先知道哪些股票后来进了指数(幸存者偏差)。这里每个调仓日用那天之前最近一期的
成分(ArcticDB `cn_market/index_weight`,Tushare 月度成分和权重,2015 年起;`scripts/arctic_import_ref.py` 导入)。

- `universe='all'`(默认):和以前一样,全市场
- 等权基准:改为期初那天的成分等权买入持有;`benchmark_mode='index'`(或 'auto'):用该指数本身的行情(含分红)
"""
from __future__ import annotations

import bisect
from datetime import timedelta
from typing import Optional

import pandas as pd

UNIVERSES: dict[str, tuple[str, str, str]] = {
    # key: (index_weight 里的 index_code, 指数行情代码, 名称)
    "csi300": ("000300.SH", "sh000300", "沪深300"),
    "csi500": ("000905.SH", "sh000905", "中证500"),
    "csi800": ("000906.SH", "sh000906", "中证800"),
    "csi1000": ("000852.SH", "sh000852", "中证1000"),
}


class Membership:
    """按期存的成分:members(day) → 那天之前(含当天)最近一期的 6 位代码集合;更早没有任何一期 → 空集。"""

    def __init__(self, periods: dict[str, frozenset[str]]):
        self._days = sorted(periods)
        self._sets = [periods[d] for d in self._days]

    def __bool__(self) -> bool:
        return bool(self._days)

    @property
    def periods(self) -> list[str]:
        return list(self._days)

    def members(self, day: str) -> frozenset[str]:
        i = bisect.bisect_right(self._days, str(day)[:10]) - 1
        return self._sets[i] if i >= 0 else frozenset()


def normalize_universe(universe: Optional[str]) -> str:
    u = (universe or "all").strip().lower()
    return u if u in UNIVERSES else "all"


def load_membership(universe: str, start: str, end: str, lib=None) -> Membership:
    """读 [start 往前 100 天, end] 的各期成分(往前多取,保证 start 当天也有可用的一期)。"""
    from arcticdb import QueryBuilder

    from services import arctic_store as st
    from services.cn_reference import INDEX_WEIGHT

    index_code = UNIVERSES[universe][0]
    lib = lib or st.get_library(st.LIB_CN, create=False)
    if not lib.has_symbol(INDEX_WEIGHT):
        return Membership({})
    lo = pd.Timestamp(start) - timedelta(days=100)
    qb = QueryBuilder()
    qb = qb[qb["index_code"] == index_code]
    df = lib.read(INDEX_WEIGHT, date_range=(lo, pd.Timestamp(end)), query_builder=qb).data
    periods: dict[str, set[str]] = {}
    for td, ts in df.index:
        periods.setdefault(pd.Timestamp(td).strftime("%Y-%m-%d"), set()).add(str(ts)[:6])
    return Membership({d: frozenset(s) for d, s in periods.items()})
