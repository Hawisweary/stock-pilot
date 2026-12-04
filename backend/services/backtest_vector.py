"""Polars 向量化回测因子预计算 — v4 QADataBridge 热点路径"""
from __future__ import annotations

import sqlite3
from typing import Dict, List, Optional

from config import DB_PATH


def polars_backtest_available() -> bool:
    try:
        import polars  # noqa: F401

        return True
    except ImportError:
        return False


def precompute_price_factors(
    start_str: str,
    end_str: str,
    lookback: int = 20,
) -> tuple[list[str], Dict[str, Dict[str, float]]]:
    """全市场逐日动量因子矩阵 {code: {date: score}}。"""
    import polars as pl

    from services.research_quotes import arctic_close_volume_rows, use_arctic

    if use_arctic():  # AFR_RESEARCH_ENGINE=arctic:ArcticDB 前复权价(D7 第 1 批)
        rows = arctic_close_volume_rows(start_str, end_str)
    else:
        conn = sqlite3.connect(DB_PATH)
        rows = conn.execute(
            """SELECT s.code, q.trade_date, q.close, q.volume
               FROM stock_daily_quotes q
               JOIN stocks s ON q.stock_id = s.id
               WHERE s.is_active = 1 AND q.trade_date BETWEEN ? AND ?
                 AND q.close IS NOT NULL
               ORDER BY s.code, q.trade_date""",
            (start_str, end_str),
        ).fetchall()
        conn.close()

    if not rows:
        return [], {}

    df = pl.DataFrame(
        {
            "code": [r[0] for r in rows],
            "date": [r[1] for r in rows],
            "close": [float(r[2]) for r in rows],
            "volume": [float(r[3] or 0) for r in rows],
        }
    ).sort(["code", "date"])

    df = df.with_columns(
        pl.col("close").pct_change().over("code").alias("ret"),
    )
    lb = max(lookback, 5)
    df = df.with_columns(
        pl.col("ret").rolling_sum(lb).over("code").alias("momentum"),
        pl.col("ret").rolling_std(lb).over("code").alias("vol"),
        (
            pl.col("volume").rolling_mean(5).over("code")
            / (pl.col("volume").rolling_mean(lb).over("code") + 1e-9)
        ).alias("vol_ratio"),
    )

    df = df.with_columns(
        (
            pl.col("momentum").fill_null(0) * 40
            + (1 / (pl.col("vol").fill_null(0.01) + 0.001)) * 0.35
            + pl.col("vol_ratio").fill_null(1) * 12.5
            + 50
        ).alias("factor_score"),
    )

    dates = df["date"].unique().sort().to_list()
    out: Dict[str, Dict[str, float]] = {}
    for row in df.filter(pl.col("factor_score").is_not_null()).iter_rows(named=True):
        code = row["code"]
        out.setdefault(code, {})[row["date"]] = round(float(row["factor_score"]), 4)
    return dates, out


def run_momentum_backtest_polars(
    days: int = 90,
    top_n: int = 5,
    lookback: int = 20,
) -> Optional[dict]:
    """Polars 加速的价格因子回测；失败返回 None 供 Python 路径 fallback。"""
    if not polars_backtest_available():
        return None
    from datetime import date, timedelta

    from services.price_backtest import calc_metrics, compute_benchmark

    end_date = date.today()
    start_date = end_date - timedelta(days=max(days + lookback + 60, 365))
    start_str, end_str = start_date.strftime("%Y-%m-%d"), end_date.strftime("%Y-%m-%d")

    dates, factor_snap = precompute_price_factors(start_str, end_str, lookback=lookback)
    if len(dates) < lookback + 10:
        return None

    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    quotes: dict = {}
    from services.research_quotes import arctic_close_volume_rows, use_arctic

    if use_arctic():
        for code, dt, close, vol in arctic_close_volume_rows(start_str, end_str):
            if close is None or float(close) <= 0:
                continue
            quotes.setdefault(code, {})[dt] = {"close": close, "volume": vol}
    else:
        for r in conn.execute(
            """SELECT s.code, q.trade_date, q.close, q.volume
               FROM stock_daily_quotes q JOIN stocks s ON q.stock_id = s.id
               WHERE s.is_active = 1 AND q.trade_date BETWEEN ? AND ?""",
            (start_str, end_str),
        ).fetchall():
            # 收盘价缺失 / 非正的行既不能估值也不能成交,当作当天没有行情
            if r["close"] is None or float(r["close"]) <= 0:
                continue
            quotes.setdefault(r["code"], {})[r["trade_date"]] = {
                "close": float(r["close"]),
                "volume": float(r["volume"] or 0),
            }
    name_map = {
        r["code"]: r["name"]
        for r in conn.execute("SELECT code, name FROM stocks WHERE is_active=1").fetchall()
    }
    conn.close()

    cutoff_idx = max(0, len(dates) - 1 - int(days * 0.65))
    dates = dates[cutoff_idx:]
    benchmark = compute_benchmark(quotes, dates)

    cash = 100000.0
    holdings: dict = {}
    daily_records: list = []
    trades: list = []
    rebalance_interval = min(5, max(1, len(dates) // 20))

    # 每只股票最近一个有行情的收盘价:停牌期间的持仓按它估值(不按 0 计)
    last_close: Dict[str, float] = {}

    for di, dt in enumerate(dates):
        available = {c: quotes[c][dt] for c in quotes if dt in quotes[c]}
        for c, q in available.items():
            last_close[c] = q["close"]
        # 可交易 = 当天有行情且有成交量;口径同 trading_rules.trade_allowed
        # (成交量 ≤ 0 或标了停牌即不能买卖,持仓不动)
        tradable = {
            c: q
            for c, q in available.items()
            if q["volume"] > 0 and not q.get("is_suspended")
        }
        if di % rebalance_interval == 0 and di >= lookback:
            # 只在可交易的股票里选,买入价一定取得到
            scores = {
                c: factor_snap[c][dt]
                for c in tradable
                if c in factor_snap and dt in factor_snap[c]
            }
            ranked = sorted(scores.items(), key=lambda x: -x[1])
            selected = [c for c, _ in ranked[:top_n]]

            for code in list(holdings):
                if code not in selected:
                    if code not in tradable:
                        # A 股停牌不能交易:今天卖不掉,继续持有,下个调仓日再处理
                        continue
                    cash += holdings[code] * tradable[code]["close"]
                    trades.append(
                        {
                            "date": dt,
                            "code": code,
                            "name": name_map.get(code, ""),
                            "action": "SELL",
                            "price": round(tradable[code]["close"], 2),
                            "shares": holdings[code],
                        }
                    )
                    del holdings[code]

            if selected and cash > 0:
                per = cash / len(selected)
                for code in selected:
                    price = tradable[code]["close"]
                    target_shares = max(0, int(per / price / 100) * 100)
                    diff = target_shares - holdings.get(code, 0)
                    if diff:
                        cash -= diff * price
                        holdings[code] = holdings.get(code, 0) + diff
                        trades.append(
                            {
                                "date": dt,
                                "code": code,
                                "name": name_map.get(code, ""),
                                "action": "BUY" if diff > 0 else "SELL",
                                "price": round(price, 2),
                                "shares": abs(diff),
                            }
                        )

        # 停牌持仓按最近一个有行情的收盘价估值
        hold_val = sum(shares * last_close.get(c, 0.0) for c, shares in holdings.items())
        daily_records.append(
            {
                "date": dt,
                "value": round(cash + hold_val, 2),
                "cash": round(cash, 2),
                "holdings": len(holdings),
            }
        )

    result = calc_metrics(
        daily_records, dates, trades, days, top_n, lookback, "equal", rebalance_interval, benchmark
    )
    result["engine"] = "polars_vector"
    return result
