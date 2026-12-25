"""qlib 自定义算子(D12):在公式里直接和当天的其他股票比。

    from services import qlib_bridge as qb
    qb.init(目录)                                     # 目录要用 export_qlib.py --pool 导出
    D.features(codes, ["IndRank($close/Ref($close, 20)-1)"])

    CSRank(x)    当天在股票池里的排名,0–1,越大排得越高
    CSZ(x)       去极值后的 z 分数
    IndRank(x)   当天在同一个申万一级行业里的排名,0–1
    IndMean(x)   同行业当天的平均(单位不变),比如 x − IndMean(x)
    Neutral(x)   去掉行业和市值的影响,再标准化

- 股票池、行业、市值都按当天的(research_clean,决策 7),和自研的清洗流水线用同一份函数,结果相同
- 不在股票池里的当天为空;同行业当天不到 MIN_IND 只有值的,IndRank / IndMean 为空
- 只用当天的值,不改变公式往前看几天;有没有用到未来由 expr_check 检查
- qlib 是一只一只算的:第一只股票要用到时,把里面那层公式对全部股票算一次,存着给后面的股票用。
  所以只查一只股票也要算全市场;kernels 必须为 1(qlib_bridge.init 已设),多进程会每个进程各算一遍
"""
from __future__ import annotations

from collections import OrderedDict

import numpy as np
import pandas as pd
from qlib.data.ops import ElemOperator

from services import research_clean as rc

MIN_IND, KEEP = 5, 6
POOL_FIELDS = ("pool", "ind", "log_mv")               # export_qlib.py --pool 导出的三个字段
_cache: "OrderedDict[tuple, object]" = OrderedDict()


def _cached(key: tuple, make):
    if key in _cache:
        _cache.move_to_end(key)
        return _cache[key]
    v = _cache[key] = make()                           # make 里可能嵌套别的截面算子,算完才占位置
    while len(_cache) > KEEP:
        _cache.popitem(last=False)
    return v


def clear() -> None:
    _cache.clear()


def _where() -> str:
    from qlib.config import C

    return str(C.dpm.get_data_uri("day"))


def _all_codes() -> list:
    from qlib.data import D

    return sorted(D.list_instruments(D.instruments("all"), as_list=True))


def _panel(feature, start: int, end: int, args: tuple) -> pd.DataFrame:
    """里面那层公式对全部股票算一遍 → 交易日序号 × 代码。"""
    codes = _all_codes()
    out = np.full((end - start + 1, len(codes)), np.nan)
    for j, c in enumerate(codes):
        s = feature.load(c, start, end, *args)
        if len(s):
            i = s.index.to_numpy(int) - start
            ok = (i >= 0) & (i < len(out))
            out[i[ok], j] = s.to_numpy(float)[ok]
    return pd.DataFrame(out, index=pd.RangeIndex(start, end + 1), columns=codes)


def _context(start: int, end: int, args: tuple) -> tuple:
    """当天的股票池、行业编号、ln(市值)。"""
    from qlib.data.base import Feature

    def make():
        pool, ind, mv = (_panel(Feature(f), start, end, args) for f in POOL_FIELDS)
        if not (pool == 1).to_numpy().any():
            raise ValueError("数据目录里没有股票池($pool):用 scripts/export_qlib.py --pool 重新导出")
        mask = pool == 1
        return rc.Pool(mask, pd.DataFrame(), {}), ind.where(ind >= 0), mv

    return _cached(("ctx", _where(), start, end, *args), make)


class CrossSection(ElemOperator):
    """当天和其他股票比的算子。子类只写 calc(面板, 股票池, 行业, ln 市值) → 面板。"""

    @staticmethod
    def calc(x: pd.DataFrame, pool: rc.Pool, ind: pd.DataFrame, log_mv: pd.DataFrame) -> pd.DataFrame:
        raise NotImplementedError

    def _load_internal(self, instrument, start_index, end_index, *args):
        def make():
            x = _panel(self.feature, start_index, end_index, args).replace([np.inf, -np.inf], np.nan)
            return self.calc(x, *_context(start_index, end_index, args)).astype("float32")

        p = _cached((str(self), _where(), start_index, end_index, *args), make)
        return p[instrument] if instrument in p.columns else pd.Series(dtype="float32")


def _by_industry(x: pd.DataFrame, pool: rc.Pool, ind: pd.DataFrame, how: str) -> pd.DataFrame:
    long = pd.DataFrame({"v": x.where(pool.mask).to_numpy().ravel(), "g": ind.to_numpy().ravel(), "d": np.repeat(np.arange(len(x)), x.shape[1])})
    use = long.dropna()
    g = use.groupby(["d", "g"], sort=False)["v"]
    r = (g.rank(pct=True) if how == "rank" else g.transform("mean")).where(g.transform("size") >= MIN_IND)
    out = np.full(len(long), np.nan)
    out[use.index.to_numpy()] = r.to_numpy()
    return pd.DataFrame(out.reshape(x.shape), index=x.index, columns=x.columns)


class CSRank(CrossSection):
    @staticmethod
    def calc(x, pool, ind, log_mv):
        return rc.rank01(x.where(pool.mask))


class CSZ(CrossSection):
    @staticmethod
    def calc(x, pool, ind, log_mv):
        return rc.clean(x, pool).values


class IndRank(CrossSection):
    @staticmethod
    def calc(x, pool, ind, log_mv):
        return _by_industry(x, pool, ind, "rank")


class IndMean(CrossSection):
    @staticmethod
    def calc(x, pool, ind, log_mv):
        return _by_industry(x, pool, ind, "mean")


class Neutral(CrossSection):
    @staticmethod
    def calc(x, pool, ind, log_mv):
        return rc.clean(x, pool, ind, log_mv).values


OPS = [CSRank, CSZ, IndRank, IndMean, Neutral]
