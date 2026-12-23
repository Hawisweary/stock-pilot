"""自研回测引擎 vs qlib 撮合:同一批订单,净值和成交差在哪(D12 第三部分第 6 步)。只读。

做法:自研引擎跑一个只用行情的策略 → 取它的每一笔成交 → 按同样顺序放进 qlib,规则一条一条打开:
  ① 只有价格 + 费率   ② 加开盘涨跌停(含历史 ST 5%)   ③ 加真实手数(100 股)
每一步相对上一步的净值差就是那条规则的影响;① 相对自研的差 = 行情、估值、费率口径的差。

    python scripts/qlib_reconcile.py --data-dir <主检出>/data --qlib <主检出>/data/qlib_data/cn_to_202506
"""
from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))


def load_own(a) -> tuple[dict, "object"]:
    from services import backtest_engine as be
    from services.trading_costs import cost_model

    # 接口只返回最近 20 笔成交;对账要全部,在算指标那一步截下来
    seen: dict = {}
    calc = be._calc_metrics

    def keep(daily_values, dates, trades, *args, **kw):
        seen.update(trades=list(trades), daily=list(daily_values))
        return calc(daily_values, dates, trades, *args, **kw)

    be._calc_metrics = keep
    try:
        r = be.run_backtest(strategy=a.strategy, days=a.days, top_n=a.top_n, lookback=20, end_date=a.end,
                            initial_cash=a.cash, min_score=0, rebalance="weekly")
    finally:
        be._calc_metrics = calc
    if r.get("error"):
        raise SystemExit(f"自研回测失败:{r['error']}")
    return {**r, "trades": seen["trades"], "daily_values": seen["daily"]}, cost_model("cn_a")


def to_qlib_orders(trades: list[dict], start: str, end: str, slippage: float):
    """自研成交(真实股数)→ qlib 复权股数(÷ $factor)。→ (订单, 行情对照)。"""
    import pandas as pd
    from qlib.data import D

    from services import arctic_store as st
    from services.research_quotes import arctic_quotes
    from scripts.export_qlib import qlib_code

    codes = sorted({t["code"] for t in trades})
    q = arctic_quotes(start, end, columns=("open", "close", "adj_ratio"), codes=codes)
    ex = {c.split(".")[0]: qlib_code(c) for c in
          st.read_panel(st.DAILY, end, end, columns=["close"], lib=st.get_library(st.LIB_CN, create=False))
          .index.get_level_values(1)}
    missing = [c for c in codes if c not in ex]                      # 期末已停牌 / 退市
    for c in missing:
        ex[c] = {"6": "SH", "9": "BJ" if c.startswith("92") else "SH", "8": "BJ", "4": "BJ"}.get(c[0], "SZ") + c
    q["q"] = q["code"].map(ex)
    f = D.features(sorted(ex[c] for c in codes), ["$open", "$close"], start, end).reset_index()
    f["trade_date"] = f["datetime"].dt.strftime("%Y-%m-%d")
    m = q.merge(f, left_on=["q", "trade_date"], right_on=["instrument", "trade_date"], how="outer", indicator=True)
    px = set(zip(m["code"], m["trade_date"]))
    ratio = (m["close"] / m["$close"]).groupby(m["code"]).agg(lambda s: s.max() / s.min() - 1)
    rows, pos, real = [], {}, []
    fac = D.features(sorted(ex[c] for c in codes), ["$factor"], start, end)["$factor"]
    last = q.sort_values("trade_date").groupby("code").tail(1).set_index("code")
    delisted, delist_gap = [], 0.0
    for t in trades:
        if (t["code"], t["date"]) not in px:
            # 退市清仓:那天已经没有行情,自研按最后收盘价卖、不扣滑点。qlib 没行情就卖不掉、一直占着现金,
            # 所以改在最后一个有行情的日子按开盘价卖,由此产生的价差单独算出来(delist_gap)
            if t.get("reason") != "delisted":
                raise SystemExit(f"{t['code']} {t['date']} 有成交但没有行情:{t}")
            r = last.loc[t["code"]]
            delisted.append(f"{t['code']} {t['date']}→{r.trade_date}")
            delist_gap += t["shares"] / r.adj_ratio * (r.open - r.close * (1 + slippage))
            t = {**t, "date": r.trade_date}
        code, f1 = t["code"], float(fac.loc[(ex[t["code"]], pd.Timestamp(t["date"]))])
        amt = t["shares"] / f1
        pos[code] = pos.get(code, 0.0) + amt * (1 if t["action"] == "BUY" else -1)
        clear = t["action"] == "SELL" and pos[code] * f1 < 1             # 剩不到 1 股 = 清仓
        if clear:
            pos[code] = 0.0
        rows.append((t["date"], ex[code], t["action"], amt, clear))
        if t["action"] == "BUY":
            real.append(t["shares"])
    real = pd.Series(real)
    audit = {"only_own": int((m["_merge"] == "left_only").sum()),
             "only_qlib": int(((m["_merge"] == "right_only") & m["$close"].notna()).sum()),
             "max_ratio_dispersion": float(ratio.max()),
             "delisted_sells": delisted, "delist_gap_yuan": round(delist_gap, 2),
             # 自研的买单是不是真实整手(2026-12-23 以前按前复权股数取整,不是)
             "buys": len(real), "buys_not_real_lot": int(((real - (real / 100).round() * 100).abs() > 1).sum()),
             "buys_under_one_real_lot": int((real < 99).sum())}
    return pd.DataFrame(rows, columns=["date", "code", "action", "amount", "clear"]), audit


def why(bad, start: str, end: str) -> dict:
    """没成交的订单按原因归类。开盘涨跌不到 9.8% 却被拦的,是 ST 的 5% 限制(2026-12-23 以前自研引擎按 10% 判断)。"""
    from qlib.data import D

    out = {"limit_st5": 0, "limit_other": 0, "no_position": 0, "under_one_lot": 0}
    if not bad:
        return out
    chg = D.features(sorted({f.code for f in bad}), ["$open/($close/(1+$change))-1", "$limit_up_open", "$limit_down_open"],
                     start, end)
    chg.columns = ["chg", "up", "dn"]
    import pandas as pd

    for f in bad:
        r = chg.loc[(f.code, pd.Timestamp(f.date))]
        if (f.action == "BUY" and r.up == 1) or (f.action == "SELL" and r.dn == 1):
            out["limit_st5" if abs(r.chg) < 0.098 else "limit_other"] += 1
        elif f.action == "SELL" and f.held <= 0:
            out["no_position"] += 1                     # 之前那笔买单没成交,跟着没得卖
        else:
            out["under_one_lot"] += 1
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--qlib", required=True)
    ap.add_argument("--strategy", default="momentum")
    ap.add_argument("--end", default="2025-06-27")
    ap.add_argument("--days", type=int, default=240)
    ap.add_argument("--top-n", type=int, default=20)
    ap.add_argument("--cash", type=float, default=1_000_000)
    a = ap.parse_args(argv)

    os.environ["AFR_RESEARCH_ENGINE"] = "arctic"
    import config

    config.DATA_DIR = a.data_dir
    config.DB_PATH = os.path.join(a.data_dir, "afr.db")
    config.ARCTIC_URI = f"lmdb://{os.path.join(a.data_dir, 'arctic')}?map_size=200GB"

    import pandas as pd

    from services import qlib_bridge as qb

    r, cm = load_own(a)
    own = pd.Series({pd.Timestamp(d["date"]): d["value"] for d in r["daily_values"]})
    trades = r["trades"]
    start, end = str(own.index[0])[:10], str(own.index[-1])[:10]
    qb.init(a.qlib)
    orders, audit = to_qlib_orders(trades, start, end, cm.slippage)

    out = {"strategy": a.strategy, "range": [start, end], "days": len(own), "cash": a.cash, "orders": len(orders),
           "quotes": audit, "own_final": round(float(own.iloc[-1]), 2),
           "own_return_pct": round((own.iloc[-1] / a.cash - 1) * 100, 3), "steps": []}
    prev = own
    for name, kw in (("① 价格 + 费率", dict(trade_unit=None, limits=False)),
                     ("② + 开盘涨跌停(含 ST 5%)", dict(trade_unit=None, limits=True)),
                     ("③ + 真实手数 100 股", dict(trade_unit=100, limits=True))):
        nav, fills = qb.replay(orders, start, end, a.cash, cm, **kw)
        nav = nav.reindex(own.index)
        bad = qb.unfilled(fills)
        out["steps"].append({
            "step": name, "final": round(float(nav.iloc[-1]), 2),
            "return_pct": round((nav.iloc[-1] / a.cash - 1) * 100, 3),
            "vs_prev_bp": round(float(nav.iloc[-1] - prev.iloc[-1]) / a.cash * 1e4, 2),
            "vs_own_bp": round(float(nav.iloc[-1] - own.iloc[-1]) / a.cash * 1e4, 2),
            "max_daily_gap_bp": round(float((nav / own - 1).abs().max()) * 1e4, 2),
            "cost": round(sum(f.cost for f in fills), 2),
            "filled_value_pct": round(100 * sum(f.got * f.price for f in fills if f.got > 0)
                                      / max(1e-9, sum(f.want * f.price for f in fills if f.got > 0)), 2),
            "unfilled": len(bad), "unfilled_why": why(bad, start, end)})
        prev = nav
    e = r.get("execution") or {}
    out["own_cost"] = {k: e.get(k) for k in ("costs", "costs_total", "idle_cash_pct_avg", "holdings_avg", "skipped")}
    # ① 的净值差应当就是两边费用之差(最低佣金的卡法不同);对不上说明行情或估值有别的差异
    out["step1_gap_unexplained_yuan"] = round(
        out["steps"][0]["final"] - out["own_final"] - (e.get("costs_total", 0) - out["steps"][0]["cost"])
        - audit["delist_gap_yuan"], 2)
    print(json.dumps(out, ensure_ascii=False, indent=1, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
