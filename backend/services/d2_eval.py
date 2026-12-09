"""V5 去留的正式检验(重构清单 D2 / 决策表第 11 条,2026-12-08)。

标准(在最终检验期、主池、20 日期限下):
  ① 样本外 RankIC 均值 ≥ 0.03 且 Newey-West t ≥ 3
  ② 对 5 个低频基线因子正交后,残差 RankIC 仍显著(NW t ≥ 2)
  ③ 扣成本后前 N 等权相对基准正超额,且 ≥ 2/3 的年份为正(至少要有 2 个完整年份才算得出)
裁决:三条都过 → 保留,只调权重;过①不过② → 用 D15 多因子模型替代;①不过 → 替换(能单独过的维度留作因子)。

5 个基线因子(D16 第 2 条):小市值 −ln(总市值)、21 日反转、12-1 动量、3 个月平均换手、EP 行业内排名(亏损股单列,
回归里加一个亏损哑变量)。价格用 ArcticDB 前复权收盘,市值 / 换手 / 市盈率用 ArcticDB daily_basic。

前瞻收益:信号日之后第 lag 个交易日收盘买入、再过 h 个交易日收盘卖出(lag 同 config.IC_ENTRY_LAG,默认 1)。
组合检验:每 h 个交易日调一次仓(不重叠),前 N 等权,换手按名单替换比例计成本;基准 = 同一天池子里全部有信号股票等权。
"""
from __future__ import annotations

import math
from typing import Optional

import numpy as np
import pandas as pd

BASELINES = ("size", "rev21", "mom12_1", "turn3m", "ep_ind")
IC_MIN, IC_T_MIN, RESID_T_MIN, YEAR_POS_FRAC = 0.03, 3.0, 2.0, 2 / 3


def nw_t(x, lag: int) -> float:
    """均值的 Newey-West t(Bartlett 核,lag 阶)。样本 < 10 返回 nan。"""
    x = np.asarray([v for v in x if v == v], float)
    n = len(x)
    if n < 10:
        return float("nan")
    d = x - x.mean()
    s = d @ d / n
    for k in range(1, min(lag, n - 1) + 1):
        s += 2 * (1 - k / (lag + 1)) * (d[k:] @ d[:-k]) / n
    return float(x.mean() / math.sqrt(s / n)) if s > 0 else float("nan")


def forward_returns(close: pd.DataFrame, h: int, lag: int = 1) -> pd.DataFrame:
    """close: 交易日 × 代码(前复权)。→ 同形状:t 日信号的前瞻收益 = close[t+lag+h] / close[t+lag] − 1。"""
    return close.shift(-(lag + h)) / close.shift(-lag) - 1


def rank_ic_series(signal: pd.DataFrame, fwd: pd.DataFrame, min_n: int = 30) -> pd.Series:
    """逐日截面 Spearman。signal / fwd 都是 日期 × 代码。"""
    s, f = signal.align(fwd, join="inner")
    out = {}
    for d in s.index:
        a, b = s.loc[d], f.loc[d]
        m = a.notna() & b.notna()
        if m.sum() >= min_n:
            out[d] = a[m].rank().corr(b[m].rank())
    return pd.Series(out, dtype=float).sort_index()


def _z(x: pd.Series) -> pd.Series:
    r = x.rank()
    sd = r.std()
    return (r - r.mean()) / sd if sd and sd > 0 else r * 0


def residualize(signal: pd.DataFrame, base: dict[str, pd.DataFrame], extra: Optional[dict[str, pd.DataFrame]] = None,
                min_n: int = 50) -> pd.DataFrame:
    """逐日:信号排名(标准化)对各基线排名(标准化)+ 哑变量做最小二乘,取残差。"""
    extra = extra or {}
    if not base and not extra:
        return pd.DataFrame()
    out = {}
    for d in signal.index:
        y = signal.loc[d]
        cols = {k: v.loc[d] for k, v in base.items() if d in v.index}
        cols.update({k: v.loc[d] for k, v in extra.items() if d in v.index})
        X = pd.DataFrame(cols).reindex(y.index)
        m = y.notna() & X.notna().all(axis=1)
        if m.sum() < min_n:
            continue
        yy = _z(y[m])
        XX = pd.DataFrame({k: (_z(X.loc[m, k]) if k in base else X.loc[m, k].astype(float)) for k in X.columns},
                          index=yy.index)
        XX["const"] = 1.0
        beta, *_ = np.linalg.lstsq(XX.values, yy.values, rcond=None)
        out[d] = pd.Series(yy.values - XX.values @ beta, index=yy.index)
    return pd.DataFrame(out).T.sort_index() if out else pd.DataFrame()


def topn_excess(signal: pd.DataFrame, fwd: pd.DataFrame, h: int, top_n: int = 20,
                round_trip_bps: float = 30.0) -> pd.DataFrame:
    """每 h 个信号日调一次仓。→ 每期一行:date、组合收益(扣成本)、基准收益、超额、换手。"""
    s, f = signal.align(fwd, join="inner")
    rows, prev = [], set()
    for d in list(s.index)[::h]:
        a, b = s.loc[d], f.loc[d]
        m = a.notna() & b.notna()
        if m.sum() < max(top_n * 2, 30):
            continue
        pick = set(a[m].sort_values(ascending=False).index[:top_n])
        turnover = 1.0 if not prev else len(pick - prev) / top_n
        cost = turnover * round_trip_bps / 1e4 * (0.5 if not prev else 1.0)
        port = float(b[list(pick)].mean()) - cost
        bench = float(b[m].mean())
        rows.append({"date": d, "port": port, "bench": bench, "excess": port - bench, "turnover": turnover})
        prev = pick
    return pd.DataFrame(rows)


def baseline_factors(close: pd.DataFrame, basic: dict[str, pd.DataFrame], industry,
                     dates) -> tuple[dict[str, pd.DataFrame], dict[str, pd.DataFrame]]:
    """→ (基线因子 {名: 日期 × 代码}, 哑变量 {"loss": …})。close 要包含 dates 之前至少 252 个交易日。"""
    dates = [d for d in dates if d in close.index]
    mv, turn, pe = basic["total_mv"], basic["turnover_rate"], basic["pe_ttm"]
    out = {
        "size": -np.log(mv.where(mv > 0)),
        "rev21": -(close / close.shift(21) - 1),
        "mom12_1": close.shift(21) / close.shift(252) - 1,
        "turn3m": turn.rolling(63, min_periods=40).mean(),
    }
    ep = (1 / pe.where(pe > 0))
    loss = (pe.isna() | (pe <= 0)).astype(float).where(mv.notna())
    static = None if callable(industry) else pd.Series(industry)
    ep_ind = {}
    for d in dates:
        if d not in ep.index:
            continue
        row = ep.loc[d]
        ind = static if static is not None else pd.Series(industry(d))
        g = ind.reindex(row.index).fillna("其他")
        r = row.groupby(g).rank(pct=True)
        ep_ind[d] = r.fillna(0.0).where(mv.loc[d].notna())  # 亏损股排名记 0,另有亏损哑变量
    out = {k: v.reindex(index=dates) for k, v in out.items()}
    out["ep_ind"] = pd.DataFrame(ep_ind).T.reindex(index=dates, columns=close.columns)
    return out, {"loss": loss.reindex(index=dates)}


def evaluate(signal: pd.DataFrame, close: pd.DataFrame, base: dict, extra: dict, h: int = 20, lag: int = 1,
             top_n: int = 20, round_trip_bps: float = 30.0) -> dict:
    """对一个信号(日期 × 代码)跑三条标准,返回数字和每条是否通过。"""
    fwd = forward_returns(close, h, lag).reindex(index=signal.index)
    ic = rank_ic_series(signal, fwd)
    c1 = {"n": int(len(ic)), "mean_rank_ic": round(float(ic.mean()), 4) if len(ic) else None,
          "nw_t": round(nw_t(ic.values, h - 1), 2) if len(ic) else None}
    c1["pass"] = bool(c1["n"] >= 10 and c1["mean_rank_ic"] >= IC_MIN and (c1["nw_t"] or 0) >= IC_T_MIN)
    res = residualize(signal, base, extra)
    ric = rank_ic_series(res, fwd) if not res.empty else pd.Series(dtype=float)
    c2 = {"n": int(len(ric)), "mean_resid_rank_ic": round(float(ric.mean()), 4) if len(ric) else None,
          "nw_t": round(nw_t(ric.values, h - 1), 2) if len(ric) else None}
    c2["pass"] = bool(c2["n"] >= 10 and (c2["mean_resid_rank_ic"] or 0) > 0 and (c2["nw_t"] or 0) >= RESID_T_MIN)
    pe = topn_excess(signal, fwd, h, top_n, round_trip_bps)
    c3: dict = {"periods": int(len(pe))}
    if len(pe):
        pe["year"] = [str(d)[:4] for d in pe["date"]]
        yearly = pe.groupby("year")["excess"].apply(lambda x: float(np.prod(1 + x) - 1))
        full_years = [y for y, g in pe.groupby("year") if len(g) * h >= 200]  # 一年约 240 个交易日,覆盖 200 天以上算完整
        c3.update({"total_excess_pct": round(float(np.prod(1 + pe["excess"]) - 1) * 100, 2),
                   "mean_turnover": round(float(pe["turnover"].mean()), 2),
                   "yearly_excess_pct": {y: round(v * 100, 2) for y, v in yearly.items()},
                   "full_years": full_years})
        if len(full_years) < 2:
            c3["pass"] = None
            c3["note"] = f"完整年份只有 {len(full_years)} 个,'≥ 2/3 年份为正' 还检验不了"
        else:
            pos = sum(yearly[y] > 0 for y in full_years) / len(full_years)
            c3["pass"] = bool(c3["total_excess_pct"] > 0 and pos >= YEAR_POS_FRAC)
    else:
        c3["pass"] = None
        c3["note"] = "没有可用的调仓期"
    return {"c1": c1, "c2": c2, "c3": c3}


def verdict(r: dict) -> str:
    c1, c2, c3 = r["c1"]["pass"], r["c2"]["pass"], r["c3"]["pass"]
    if not c1:
        return "①不过 → 替换(能单独过 D15 的维度留作因子)"
    if not c2:
        return "过①不过② → 用 D15 多因子模型替代"
    if c3 is None:
        return "①②通过,③样本不足 → 暂不裁决,等样本"
    return "三条都过 → 保留,只调权重" if c3 else "过①②不过③ → 扣成本后没有超额,按替换处理并复核成本口径"
