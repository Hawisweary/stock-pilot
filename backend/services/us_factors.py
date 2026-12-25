"""美股价量因子(D1 第一批):标普 500 历史成分,只用行情算得出来的经典因子。只读。

市值、盈利收益率要股本和财报(SEC),这里没有。规模用 60 日平均成交额代替,只当控制变量,不当因子。
每个因子只用当天及以前的数据;价格用后复权,成交额用原始价 × 原始股数(不受拆股影响)。
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Optional

import numpy as np
import pandas as pd

MIN_HISTORY = 252          # 进股票池至少要有这么多个交易日的行情
DELIST_GAP = 60            # 最后一根行情距数据末尾超过这么多个交易日 = 已退市 / 被收购

# 编号 → (给人看的名字, 按文献该是哪个方向:+1 = 值越大越好)
FACTORS = {
    "US01": ("过去 5 日涨幅", -1), "US02": ("过去 1 个月涨幅", -1), "US03": ("12 个月涨幅(去掉最近 1 个月)", 1),
    "US04": ("6 个月涨幅(去掉最近 1 个月)", 1), "US05": ("离 52 周最高价多近", 1), "US06": ("20 日波动", -1), "US07": ("一年波动", -1),
    "US08": ("贝塔(跟大盘涨跌的幅度)", -1), "US09": ("一个月里最大的单日涨幅", -1), "US10": ("去掉大盘后的 60 日波动", -1),
    "US11": ("成交额放大(5 日 ÷ 60 日)", 1), "US12": ("难成交程度(涨跌幅 ÷ 成交额)", 1), "US13": ("一年前同月的涨幅", 1),
}


@dataclass(frozen=True)
class Panel:
    """都是 日期 × 股票代码。"""
    close: pd.DataFrame        # 后复权
    amount: pd.DataFrame       # 成交额,美元
    member: pd.DataFrame       # bool:当天在标普 500 里

    def until(self, d) -> "Panel":
        return replace(self, **{k: getattr(self, k).loc[:d] for k in ("close", "amount", "member")})


def member_mask(universe: pd.DataFrame, dates: pd.DatetimeIndex, codes) -> pd.DataFrame:
    m = pd.DataFrame(False, index=dates, columns=codes)
    for inst, a, b in universe[["instrument", "start", "end"]].itertuples(index=False):
        if inst in m.columns:
            m.loc[(dates >= pd.Timestamp(a)) & (dates <= (pd.Timestamp(b) if b else dates[-1])), inst] = True
    return m


def load(start, end, lib=None) -> Panel:
    from services import arctic_store as st

    lib = lib if lib is not None else st.get_library(st.LIB_US, create=False)
    d = st.read_panel(st.DAILY, start, end, columns=["close", "volume"], lib=lib)
    f = st.read_panel(st.ADJ, start, end, lib=lib)["adj_factor"]
    close = d["close"].where(d["close"] > 0)
    adj = (close * f.reindex(d.index)).unstack("ts_code").sort_index()
    amt = (close * d["volume"]).unstack("ts_code").sort_index()
    return Panel(adj, amt, member_mask(lib.read("universe").data, adj.index, adj.columns))


def pool(p: Panel) -> pd.DataFrame:
    """当天在标普 500 里、当天有行情、有一年以上历史。"""
    return p.member & p.close.notna() & (p.close.notna().cumsum() >= MIN_HISTORY)


def size_proxy(p: Panel) -> pd.DataFrame:
    return np.log(p.amount.where(p.amount > 0).rolling(60, min_periods=40).mean())


def forward_returns(p: Panel, h: int, lag: int = 1) -> pd.DataFrame:
    """t 日收盘后出信号,t+lag 日收盘买,再过 h 个交易日收盘卖。中途退市 / 被收购的按最后收盘价算(当成拿回现金)。"""
    c = p.close
    has = c.notna().to_numpy()
    last = np.where(has.any(axis=0), len(c) - 1 - has[::-1].argmax(axis=0), -1)
    gone = last < len(c) - 1 - DELIST_GAP
    out = c.ffill(limit=h + 1).where(c.notna() | gone[None, :])
    return out.shift(-(lag + h)) / c.shift(-lag) - 1


def compute(p: Panel, only: Optional[list] = None) -> dict[str, pd.DataFrame]:
    c = p.close
    r = c.pct_change(fill_method=None)
    roll = lambda x, n: x.rolling(n, min_periods=int(n * 0.8))  # noqa: E731
    mkt = r.where(p.member).mean(axis=1)                        # 大盘 = 当天成分股等权
    amt = p.amount.where(p.amount > 0)

    def beta(n):
        m = pd.DataFrame(np.broadcast_to(mkt.to_numpy()[:, None], r.shape), r.index, r.columns).where(r.notna())
        return (roll(r * m, n).mean() - roll(r, n).mean() * roll(m, n).mean()) / roll(m, n).var(ddof=0), m

    def resid_vol(n):
        b, m = beta(n)
        return np.sqrt((roll(r, n).var(ddof=0) - b ** 2 * roll(m, n).var(ddof=0)).clip(lower=0))

    calc = {
        "US01": lambda: c / c.shift(5) - 1, "US02": lambda: c / c.shift(21) - 1, "US03": lambda: c.shift(21) / c.shift(252) - 1,
        "US04": lambda: c.shift(21) / c.shift(126) - 1, "US05": lambda: c / roll(c, 252).max(), "US06": lambda: roll(r, 20).std(),
        "US07": lambda: roll(r, 252).std(), "US08": lambda: beta(252)[0], "US09": lambda: roll(r, 21).max(), "US10": lambda: resid_vol(60),
        "US11": lambda: roll(amt, 5).mean() / roll(amt, 60).mean(), "US12": lambda: roll(r.abs() / amt, 60).mean() * 1e9,
        "US13": lambda: c.shift(231) / c.shift(252) - 1,        # 未来 20 日在去年的同一段
    }
    return {k: calc[k]().where(c.notna()) for k in (only or FACTORS)}
