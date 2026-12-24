"""D14 收益归因:一个模拟组合从建立到现在的赚亏,有多少来自大盘、风格、行业,多少是个股自己的。

- 每天收盘的持仓和现金从交易流水还原(买卖、送转、分红都在流水里),按原始收盘价估值
- 当天赚亏(元)= Σ 昨收持仓市值 × 个股当天收益 + 买卖当天;个股收益再按风险模型(services/risk_model)拆开
- 按"元"累加再除以初始资金:每一块加起来正好等于总收益,不用做复利近似
- "买卖当天" = 总赚亏 − 上面几块,再拆三项:佣金印花税;记错的成交价(12/5 修好以前,有些单按前一天的开盘价记账,
  quote_date 早于 trade_date;历史成交不重算);其余 = 当天成交价到收盘的涨跌
- 没有流水的日子持仓不变。只读
"""
from __future__ import annotations

from typing import Optional

import numpy as np
import pandas as pd

from services import risk_model as rm

PARTS = {"market": "大盘", "style": "风格", "industry": "行业", "specific": "个股自己", "trading": "买卖当天"}
MIN_DAYS = 5


def rebuild(journal: pd.DataFrame, initial: float, days: pd.DatetimeIndex) -> tuple[pd.DataFrame, pd.Series]:
    """流水 → (每天收盘后的股数 日期 × 代码, 每天收盘后的现金)。非交易日的流水算到下一个交易日。"""
    at = days.searchsorted(pd.to_datetime(journal["trade_date"]))
    j = journal.assign(at=at)[at < len(days)]
    sign = j["action"].str.upper().map({"BUY": 1, "BONUS": 1, "SELL": -1}).fillna(0)
    sh = (j["shares"] * sign).groupby([j["at"], j["code"]]).sum().unstack(fill_value=0)
    cash = j.groupby("at")["cash_delta"].sum()
    return (sh.reindex(range(len(days)), fill_value=0).cumsum().set_axis(days),
            initial + cash.reindex(range(len(days)), fill_value=0.0).cumsum().set_axis(days))


def attribute(shares: pd.DataFrame, cash: pd.Series, close: pd.DataFrame, factors: pd.DataFrame, stocks: pd.DataFrame, initial: float) -> dict:
    """close:原始收盘价(停牌用前一天的)。→ 每天各因子 / 个股特质 / 买卖 的元数。"""
    val = shares * close.reindex(index=shares.index, columns=shares.columns).ffill()
    nav = cash + val.sum(axis=1)
    pnl = nav.diff()
    pnl.iloc[0] = nav.iloc[0] - initial
    s = stocks.assign(v=val.shift(1).stack().reindex(pd.MultiIndex.from_frame(stocks[["date", "code"]])).to_numpy())
    s = s[s["v"] > 0]
    F = factors.reindex(shares.index)
    by = pd.DataFrame(0.0, index=shares.index, columns=factors.columns)
    by[rm.MKT] = s.groupby("date")["v"].sum().reindex(by.index, fill_value=0) * F[rm.MKT]
    ind = s.groupby(["date", "industry"])["v"].sum().unstack(fill_value=0).reindex(by.index, fill_value=0)
    by[ind.columns] = ind * F[ind.columns]
    for k in rm.STYLES:
        by[k] = (s["v"] * s[k]).groupby(s["date"]).sum().reindex(by.index, fill_value=0) * F[k]
    by = by.fillna(0.0)
    spec = (s["v"] * s["spec"].fillna(0)).groupby(s["date"]).sum().reindex(by.index, fill_value=0)
    return {"nav": nav, "pnl": pnl, "by_factor": by, "specific": spec, "trading": pnl - by.sum(axis=1) - spec}


def _pp(x: float, initial: float) -> float:
    return round(float(x) / initial * 100, 2)


def mispriced(j: pd.DataFrame, open_: pd.DataFrame) -> float:
    """按前一天价格记账的单,比按当天开盘价记多赚(正)或少赚(负)多少元。"""
    side = j["action"].str.upper().map({"BUY": 1, "SELL": -1})
    late = j[side.notna() & j["quote_date"].notna() & (j["quote_date"] < j["trade_date"])]
    if late.empty:
        return 0.0
    px = open_.stack().reindex(pd.MultiIndex.from_arrays([pd.to_datetime(late["trade_date"]), late["code"]])).to_numpy()
    return float(np.nansum((px - late["raw_price"].to_numpy(float)) * late["shares"].to_numpy(float) * side[late.index].to_numpy()))


def summarize(a: dict, initial: float, fees: float, wrong: float = 0.0) -> dict:
    by = a["by_factor"]
    g = by.T.groupby(rm.group_of).sum().T.reindex(columns=["market", "style", "industry"], fill_value=0.0)
    daily = g.assign(specific=a["specific"], trading=a["trading"])
    tot = daily.sum()
    active = a["specific"][a["specific"] != 0]
    t = float(active.mean() / active.std(ddof=1) * np.sqrt(len(active))) if len(active) > 20 and active.std() > 0 else None
    cum = daily.cumsum() / initial * 100
    named = lambda cols: sorted(({"id": c, "name": rm.STYLES.get(c, c), "pp": _pp(by[c].sum(), initial)} for c in cols), key=lambda r: -abs(r["pp"]))  # noqa: E731
    return {
        "total_pp": _pp(a["pnl"].sum(), initial),
        "parts": [{"id": k, "name": n, "pp": _pp(tot[k], initial)} for k, n in PARTS.items()],
        "trading": {"fees": -_pp(fees, initial), "wrong_price": _pp(wrong, initial), "intraday": round(_pp(tot["trading"], initial) + _pp(fees, initial) - _pp(wrong, initial), 2)},
        "specific_t": round(t, 1) if t is not None else None, "days": len(by),
        "styles": named(list(rm.STYLES)),
        "industries": [r for r in named([c for c in by.columns if rm.group_of(c) == "industry"]) if r["pp"] != 0],
        "curve": [{"date": d.strftime("%Y-%m-%d"), "total": round(float(x.sum()), 2), "specific": round(float(x["specific"]), 2)} for d, x in cum.iterrows()],
    }


def risk_now(shares: pd.Series, price: pd.Series, nav: float, model: dict) -> Optional[dict]:
    """最新持仓的事前风险和风格暴露。"""
    held = shares[shares > 0]
    latest = model["latest"].reindex(held.index).dropna(subset=["industry"])
    if latest.empty or not nav > 0:
        return None
    w = held[latest.index] * price[latest.index] / nav
    X = rm.exposures(latest, list(model["factors"].columns))
    out = rm.decompose_risk(w, X, rm.ewma_cov(model["factors"]), latest["spec_var"])
    tilt = (w / w.sum()) @ latest[list(rm.STYLES)].astype(float)            # 只看股票部分:0 = 和大盘一样
    out["styles"] = [{"id": k, "name": n, "z": round(float(tilt[k]), 2)} for k, n in rm.STYLES.items()]
    return out


def compute(portfolio_id: int) -> dict:
    from db_util import connect_db
    from services import arctic_store as st

    conn = connect_db(ro=True)
    try:
        pf = conn.execute("SELECT initial_cash FROM portfolios WHERE id=?", (portfolio_id,)).fetchone()
        rows = conn.execute("SELECT trade_date, code, action, shares, cash_delta, COALESCE(commission,0)+COALESCE(tax,0), "
                            "substr(quote_date,1,10), COALESCE(raw_price, price) FROM trade_journal "
                            "WHERE portfolio_id=? ORDER BY trade_date, id", (portfolio_id,)).fetchall()
    finally:
        conn.close()
    if not pf:
        return {"pending": "没有这个组合"}
    if not rows:
        return {"pending": "还没有买卖过"}
    j = pd.DataFrame([tuple(r) for r in rows], columns=["trade_date", "code", "action", "shares", "cash_delta", "fee", "quote_date", "raw_price"])
    j["code"], j["trade_date"], j["cash_delta"] = j["code"].astype(str), j["trade_date"].str[:10], j["cash_delta"].fillna(0.0).astype(float)
    codes = sorted(j["code"].unique())
    model = rm.load_model(codes)
    if model is None:
        return {"pending": "风险模型还没算过，每天收盘后更新"}
    f = model["factors"]
    days = f.index[f.index >= pd.Timestamp(j["trade_date"].iloc[0])]
    if pd.Timestamp(j["trade_date"].iloc[0]) < f.index[0]:
        return {"pending": f"组合比风险模型早，模型从 {model['meta']['start']} 开始"}
    if len(days) < MIN_DAYS:
        return {"pending": f"才 {len(days)} 个交易日，满 {MIN_DAYS} 天再算"}
    initial = float(pf[0])
    shares, cash = rebuild(j, initial, days)
    d = st.read_daily(days[0] - pd.Timedelta(days=30), days[-1], codes=st.to_ts_codes(codes), columns=["open", "close"],
                      lib=st.get_library(st.LIB_CN, create=False))
    open_, close = (d[k].unstack("ts_code").rename(columns=lambda c: c[:6]) for k in ("open", "close"))
    close = close.ffill()
    a = attribute(shares, cash, close, f, model["stocks"], initial)
    done = j[j["trade_date"] <= days[-1].strftime("%Y-%m-%d")]
    return {"start": days[0].strftime("%Y-%m-%d"), "as_of": days[-1].strftime("%Y-%m-%d"), **summarize(a, initial, float(done["fee"].sum()), mispriced(done, open_)),
            "risk": risk_now(shares.iloc[-1], close.iloc[-1], float(a["nav"].iloc[-1]), model)}
