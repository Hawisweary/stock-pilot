"""研究脚本共用的取数(只读)。以前每个脚本各抄一份,股票池、行业口径还不一样;现在统一走 research_clean。

    from services.study_inputs import load
    s = load("2016-01-01", None, step=20, basic=("total_mv", "pe_ttm", "pb"))
    s.dates                 信号日(每 step 个交易日一个,末尾留 60 个交易日给前瞻收益)
    s.close / s.px / s.basic   前复权行情、每日指标:日期 × 6 位代码的宽表(全部股票,含退市股)
    s.industry(d)           当天的申万二级(没记录的股票用现在的分类);s.industry_mode 说明用的是哪种
    s.pool.mask             统一股票池(决策 7),只有信号日
    s.clean(raw)            股票池 → 去极值 → z 分数;neutral=True 再去掉申万一级行业和市值

先在全市场上算信号(分位、行业平均要全市场才和线上一致),最后再用 s.pool.mask 遮。
日期用 'YYYY-MM-DD' 字符串,代码用 6 位,和研究脚本原来的写法一致。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta
from typing import Callable, Optional

import pandas as pd

from services import research_clean as rc

FORWARD = 60


@dataclass
class Inputs:
    dates: list
    close: pd.DataFrame
    px: dict
    basic: dict
    industry: Callable[[str], pd.Series]
    cycle: pd.Series
    pool: rc.Pool
    industry_l1: pd.DataFrame
    log_mv: pd.DataFrame
    meta: dict = field(default_factory=dict)
    long: Optional[pd.DataFrame] = None

    @property
    def industry_mode(self) -> str:
        return self.meta["industry_mode"]

    def clean(self, raw: pd.DataFrame, neutral: bool = False) -> pd.DataFrame:
        extra = (self.industry_l1, self.log_mv) if neutral else ()
        return rc.clean(raw, self.pool, *extra).values


def day_str(index) -> list:
    return [pd.Timestamp(d).strftime("%Y-%m-%d") for d in index]


def wide(s: pd.Series) -> pd.DataFrame:
    """(日期, ts_code) 长表的一列 → 日期 × 6 位代码。"""
    return relabel(s.unstack("ts_code"))


def relabel(w: pd.DataFrame) -> pd.DataFrame:
    w = w.copy(deep=False)
    w.columns = [str(c)[:6] for c in w.columns]
    w.index = day_str(w.index)
    return w


def wide_by_year(symbol: str, col: str, lo, hi, lib, adjust: bool = False) -> pd.DataFrame:
    """按年分段读,省内存。adjust:后复权收盘价(后复权不依赖截止日,分段读也一致)。"""
    from services import arctic_store as st

    a, b = pd.Timestamp(lo), pd.Timestamp(hi) if hi else pd.Timestamp.now()
    out = []
    for y in range(a.year, b.year + 1):
        s, e = max(a, pd.Timestamp(y, 1, 1)), min(b, pd.Timestamp(y, 12, 31))
        d = st.read_daily(s, e, columns=[col], adjust="hfq", lib=lib) if adjust else st.read_panel(symbol, s, e, columns=[col], lib=lib)
        if len(d):
            out.append(d[col].unstack("ts_code").astype("float32"))
    return pd.concat(out).sort_index()


def signal_dates(tdates: list, start: str, end: Optional[str], step: int) -> list:
    last_ok = tdates[-FORWARD - 1] if len(tdates) > FORWARD else tdates[-1]
    return [d for d in tdates if start <= d <= min(end or last_ok, last_ok)][::step]


def current_industry() -> tuple[pd.Series, pd.Series]:
    """→ (现在的行业 {6 位代码: 名称}, 是不是周期行业)。口径同线上 V5。"""
    from db_util import connect_db
    from services.industry_normalize import normalize_industry
    from services.valuation_engine import _is_cycle_industry

    conn = connect_db(ro=True)
    try:
        rows = conn.execute("SELECT code, industry_sw, industry_sw2 FROM stocks").fetchall()
    finally:
        conn.close()
    ind = {c: (normalize_industry(i2) or i2) if i2 else (normalize_industry(i1) or i1 or "其他") for c, i1, i2 in rows if c}
    return pd.Series(ind), pd.Series({c: _is_cycle_industry(i2, i1) for c, i1, i2 in rows if c})


def industry_by_day(members: pd.DataFrame, codes, current: pd.Series) -> Callable[[str], pd.Series]:
    """申万成员区间表 → 按日期给"代码 → 当天申万二级"的函数;没记录的股票用现在的分类。codes 是 ts_code。"""
    from services.industry_normalize import normalize_industry

    cache: dict = {}

    def on(d: str) -> pd.Series:
        if d not in cache:
            row = rc.industry_panel(members, pd.DatetimeIndex([d]), codes, level="l2_name").iloc[0].dropna()
            row.index = [str(c)[:6] for c in row.index]
            names = {n: normalize_industry(n) or n for n in row.unique()}
            cache[d] = row.map(names).combine_first(current)
        return cache[d]

    return on


def load(start: str, end: Optional[str] = None, *, step: int = 20, px=("close",), basic=("total_mv",), lead_days: int = 420,
         tail_days: int = 110, rules: rc.PoolRules = rc.PoolRules(), staging: Optional[str] = None, lib=None,
         keep_long: bool = False) -> Inputs:
    """end 之后多读 tail_days 天给前瞻收益用。staging:库里没有历史名称 / 历史行业时(开发机)从哪个下载目录读。"""
    from services import arctic_store as st

    lib = lib or st.get_library(st.LIB_CN, create=False)
    lo = pd.Timestamp(start) - timedelta(days=lead_days)
    hi = pd.Timestamp(end) + timedelta(days=tail_days) if end else None
    ctx = rc.load_context(start, hi, lib=lib, rules=rules, staging=staging)
    dates = signal_dates(day_str(ctx.pool.mask.index), start, end, step)
    at = pd.DatetimeIndex(dates)
    ts_codes = list(ctx.pool.mask.columns)
    pool = rc.Pool(relabel(ctx.pool.mask.loc[at]), ctx.pool.dropped.loc[at], ctx.pool.rules)
    l1, log_mv, source = relabel(ctx.industry.loc[at]), relabel(ctx.log_mv.loc[at]), ctx.source
    del ctx

    long = st.read_daily(lo, hi, columns=list(px), adjust="qfq", lib=lib)
    w = {c: wide(long[c]) for c in px}
    close = w["close"]
    b = st.read_panel(st.BASIC, lo, hi, columns=list(basic), lib=lib)
    bs = {c: wide(b[c]).reindex(index=close.index, columns=close.columns) for c in basic}
    del b
    current, cycle = current_industry()
    members, _ = rc.load_members(lib, staging)
    meta = {"pool_rules": pool.rules, "pool_median": int(pool.mask.sum(axis=1).median()), "pool_dropped_mean": pool.dropped.mean().round(0).to_dict(),
            "names_from": source["names"], "industry_from": source["industry"], "industry_mode": "pit"}
    return Inputs(dates, close, w, bs, industry_by_day(members, ts_codes, current), cycle, pool, l1, log_mv, meta, long if keep_long else None)
