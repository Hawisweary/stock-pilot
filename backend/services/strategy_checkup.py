"""策略体检(D3):一个选股规则,扣掉费用后比"整个股票池平均买"多赚吗?比同样只数的瞎选强吗?只算不写库。

所有表都是 交易日 × 代码。信号日 t 收盘后出名单,t+1 开盘成交:停牌、开盘就涨停的买不进(换下一只),停牌、开盘就跌停的卖不掉(占着那份钱)。
每次调仓都把买得进卖得掉的重新平均分。每个策略按不同的开始日各跑一份再取平均,避免结果只靠某一天。
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import numpy as np
import pandas as pd

PATH = Path(__file__).with_name("strategy_checkup.json")            # 结果的快照,scripts/strategy_checkup.py --snapshot 写
BUY, SELL = 0.00131, 0.00181          # 佣金 0.03%、过户 0.001%、滑点 0.1%,卖出再加印花税 0.05%


@dataclass
class Market:
    days: list
    codes: list
    open: np.ndarray                   # 复权开盘,停牌用前一天收盘
    close: np.ndarray                  # 复权收盘,停牌用前一天
    can_buy: np.ndarray                # 当天开盘买得进
    can_sell: np.ndarray
    pool: np.ndarray                   # 当天收盘时在不在股票池


def market(open_: pd.DataFrame, close: pd.DataFrame, pool: pd.DataFrame, limit: pd.DataFrame) -> Market:
    """limit:当天涨跌停幅度(%)。"""
    c = close.ffill()
    prev = c.shift(1)
    traded = open_.notna() & close.notna() & (open_ > 0)
    gap = (open_ / prev - 1) * 100
    p = pool.reindex(index=close.index, columns=close.columns)
    return Market(list(close.index), list(close.columns), open_.where(traded, prev).to_numpy(float), c.to_numpy(float),
                  (traded & (gap < limit - 0.5)).to_numpy(), (traded & (gap > -(limit - 0.5))).to_numpy(), p.where(p.notna(), False).to_numpy(bool))


def ranked(score: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """分高的在前;同分的随机排,不让代码顺序决定买谁。"""
    ok = np.flatnonzero(np.isfinite(score))
    return ok[np.lexsort((rng.random(len(ok)), -score[ok]))]


def run_book(m: Market, scores: np.ndarray, n: Optional[int], step: int, start: int, first: int, rng: np.random.Generator) -> dict:
    """→ {ret: 每天收益(成交前为空), picks: [(成交日, 买入的列号)], turnover: 年换手(单边)}。空出来的名额留现金。n 为空 = 有分的全买。"""
    T, everyone = len(m.days), n is None
    ret, picks, traded = np.full(T, np.nan), [], 0.0
    cols, sh, cash, last = np.array([], int), np.array([]), 1.0, 1.0
    trades = list(range(first + start, T, step))
    for k, t in enumerate(trades):
        order = ranked(np.where(m.pool[t - 1], scores[t - 1], np.nan), rng)
        want = order[m.can_buy[t, order]]
        if everyone:
            n = max(1, len(np.union1d(want, cols[~m.can_sell[t, cols]])))
        want = want[:n]
        val = sh * m.open[t, cols]
        nav = val.sum() + cash
        stuck = ~m.can_sell[t, cols]
        kept, kept_val = cols[stuck], val[stuck]
        want = want[~np.isin(want, kept)][:max(0, n - len(kept))]
        slot = min((nav - kept_val.sum()) / max(1, n - len(kept)), nav / n * 1.5) if len(want) else 0.0
        old = dict(zip(cols[~stuck], val[~stuck]))
        new = np.full(len(want), slot)
        up, buys = sum(max(0.0, slot - old.get(c, 0.0)) for c in want), set(want)
        down = sum(max(0.0, v - (slot if c in buys else 0.0)) for c, v in old.items())
        fee = BUY * up + SELL * down
        traded += (up + down) / 2 / nav
        cash = nav - kept_val.sum() - new.sum() - fee
        cols = np.concatenate([kept, want]).astype(int)
        sh = np.concatenate([kept_val, new]) / m.open[t, cols]
        picks.append((t, want))
        end = trades[k + 1] if k + 1 < len(trades) else T
        path = m.close[t:end][:, cols] @ sh + cash
        ret[t:end] = path / np.concatenate([[last], path[:-1]]) - 1
        last = path[-1]
    return {"ret": ret, "picks": picks, "turnover": traded / max(1, T - trades[0]) * 244}


def atr(high: pd.DataFrame, low: pd.DataFrame, close: pd.DataFrame, n: int = 20) -> np.ndarray:
    prev = close.shift(1)
    tr = np.maximum(np.maximum(high - low, (high - prev).abs()), (low - prev).abs())
    return tr.rolling(n, min_periods=n // 2).mean().to_numpy(float)


def run_turtle(m: Market, scores: np.ndarray, a: np.ndarray, n: int, first: int, rng: np.random.Generator) -> dict:
    """有空位就按分买(每份 1/n),收盘跌破 买入价 − 2 × ATR 次日开盘卖。没有别的卖出条件(和 backtest_engine 一致)。"""
    T = len(m.days)
    ret, picks, traded = np.full(T, np.nan), [], 0.0
    hold: dict[int, list] = {}                                     # 列号 → [份额, 止损价]
    cash, last = 1.0, 1.0
    for t in range(first, T):
        for c in [c for c, (_, stop) in hold.items() if m.close[t - 1, c] < stop and m.can_sell[t, c]]:
            v = hold.pop(c)[0] * m.open[t, c]
            cash += v * (1 - SELL)
            traded += v / last / 2
        free = n - len(hold)
        if free:
            order = ranked(np.where(m.pool[t - 1], scores[t - 1], np.nan), rng)
            want = [c for c in order[:n * 4] if c not in hold and m.can_buy[t, c]][:free]
            slot = (cash + sum(s * m.open[t, c] for c, (s, _) in hold.items())) / n
            for c in want:
                v = min(slot, cash / (1 + BUY))
                if v <= 0 or not np.isfinite(a[t - 1, c]):
                    continue
                hold[c] = [v / m.open[t, c], m.open[t, c] - 2 * a[t - 1, c]]
                cash -= v * (1 + BUY)
                traded += v / last / 2
            picks.append((t, np.array(want, int)))
        nav = cash + sum(s * m.close[t, c] for c, (s, _) in hold.items())
        ret[t] = nav / last - 1
        last = nav
    return {"ret": ret, "picks": picks, "turnover": traded / max(1, T - first) * 244}


def pool_return(m: Market, first: int, step: int = 20, offsets: int = 4) -> np.ndarray:
    """整个股票池平均买,每 20 天重新平均一次,不算费用。"""
    T, out = len(m.days), []
    for o in range(offsets):
        r = np.full(T, np.nan)
        trades = list(range(first + o * step // offsets, T, step))
        for k, t in enumerate(trades):
            cols = np.flatnonzero(m.pool[t - 1] & m.can_buy[t])
            end = trades[k + 1] if k + 1 < len(trades) else T - 1
            path = (m.open[[*range(t, end), end]][:, cols] / m.open[t, cols]).mean(axis=1)      # 开盘到开盘
            r[t:end] = path[1:] / path[:-1] - 1
        out.append(r)
    return np.nanmean(out, axis=0)


def period_excess(m: Market, picks: list, step: int) -> np.ndarray:
    """每次买的那几只到下次调仓(开盘到开盘)的平均收益 − 同期股票池平均。不含费用。"""
    out = []
    for t, cols in picks:
        if t + step >= len(m.days) or not len(cols):
            out.append(np.nan)
            continue
        g = np.flatnonzero(m.pool[t - 1] & m.can_buy[t])
        r = m.open[t + step] / m.open[t] - 1
        out.append(r[cols].mean() - r[g].mean())
    return np.array(out)


def random_excess(m: Market, trades: list, n: int, step: int, draws: int, rng: np.random.Generator) -> np.ndarray:
    """同样的调仓日、同样只数瞎选 draws 遍。→ 调仓日 × draws 的超额(不含费用)。"""
    out = np.full((len(trades), draws), np.nan)
    for i, t in enumerate(trades):
        if t + step >= len(m.days):
            continue
        g = np.flatnonzero(m.pool[t - 1] & m.can_buy[t])
        r = m.open[t + step, g] / m.open[t, g] - 1
        out[i] = r[rng.integers(0, len(g), (draws, n))].mean(axis=1) - r.mean()
    return out


def summary(ret: np.ndarray, bench: np.ndarray, lag: int = 20) -> dict:
    """一段里的年化、比股票池每年多赚、检验值、最大回撤。"""
    from services.d2_eval import nw_t

    ok = np.isfinite(ret) & np.isfinite(bench)
    r, b = ret[ok], bench[ok]
    nav = np.cumprod(1 + r)
    return {"days": int(ok.sum()), "ann_pct": round(float((nav[-1] ** (244 / len(r)) - 1) * 100), 1),
            "pool_ann_pct": round(float((np.prod(1 + b) ** (244 / len(b)) - 1) * 100), 1),
            "net_excess_ann_pct": round(float((r - b).mean() * 24400), 1), "net_excess_t": round(nw_t(r - b, lag), 2),
            "max_dd_pct": round(float((nav / np.maximum(np.maximum.accumulate(nav), 1) - 1).min() * 100), 1),
            "sharpe": round(float(r.mean() / r.std() * np.sqrt(244)), 2)}


def beat_random(mine: Optional[float], random: np.ndarray) -> float:
    """瞎选里有多大比例不比它差(越小越不像运气)。"""
    return float((1 + (random >= mine).sum()) / (1 + len(random)))
