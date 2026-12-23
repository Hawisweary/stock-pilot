"""统一回测引擎 — 综合分/单因子/动量策略，含成本、T+1、基准"""
from __future__ import annotations

import contextvars
import json
import logging
import math
import os
import sqlite3
import time
from datetime import date, datetime, timedelta
from typing import Dict, List, Optional

from config import BACKTEST_INCLUDE_DELISTED, DB_PATH
from services.trading_costs import cost_model, limit_prices
from services.trading_rules import (
    BACKTEST_COMMISSION,
    COMMISSION,
    SLIPPAGE,
    STAMP_TAX,
    trade_allowed,
)
from services.strategies.turtle import turtle_atr, turtle_should_exit
from services.strategy_registry import effective_v5_strategy, normalize_strategy_id
from services.strategy_selector import backtest_excluded_codes, compute_backtest_day_scores, load_dividend_yield_snap, load_reversal_eligible_snap, v5_exclude_kinds
from services.v5_score_query import load_composite_snap_mode, load_score_snap_range, resolve_score_spec
from services.v5_scorer import v5_tech_mode


def _arctic_backtest_quotes(start_str: str, end_str: str, extra_codes=()) -> Dict[str, Dict[str, dict]]:
    """回测行情(ArcticDB 前复权价,股数),形状同 SQLite 分支:{code: {date: {close, volume, open, high, low, change_pct, is_suspended}}}。
    停牌日没有行(Tushare 不出停牌股日线),有行的都是 is_suspended=0。股票池 = stocks 表 is_active=1 + extra_codes(窗口内退市的)。"""
    from services.research_quotes import arctic_quotes, stock_codes

    codes = list(stock_codes(True)) + [c for c in extra_codes]
    df = arctic_quotes(start_str, end_str, columns=("close", "volume", "amount", "open", "high", "low", "change_pct", "adj_ratio"),
                       codes=codes)
    quotes: Dict[str, Dict[str, dict]] = {}
    for r in df.itertuples(index=False):
        c = float(r.close) if r.close == r.close else 0.0
        quotes.setdefault(r.code, {})[r.trade_date] = {
            "close": c,
            "volume": float(r.volume) if r.volume == r.volume else 0.0,
            "amount": float(r.amount) if r.amount == r.amount else 0.0,   # 元(P18 成交量上限 / 冲击成本用)
            "open": float(r.open) if r.open == r.open and r.open else c,
            "high": float(r.high) if r.high == r.high and r.high else c,
            "low": float(r.low) if r.low == r.low and r.low else c,
            "change_pct": float(r.change_pct) if r.change_pct == r.change_pct else 0.0,
            "is_suspended": 0,
            "adj_ratio": float(r.adj_ratio) if r.adj_ratio == r.adj_ratio and r.adj_ratio > 0 else 1.0,
        }
    return quotes


def mark_st(quotes: Dict[str, Dict[str, dict]]) -> str:
    """给历史上处于 ST 的日子标 is_st=True(涨跌停幅度不同)。→ 名称数据来源;none = 没有名称数据,全按非 ST。"""
    import os

    import config
    from services import cn_reference as ref

    try:
        names, src = ref.load_names(staging=os.path.join(config.DATA_DIR, "staging", "tushare"))
    except Exception:  # noqa: BLE001 — 没有 ArcticDB 的环境(测试 / 只有 SQLite)照旧能回测
        logging.getLogger(__name__).warning("读不到历史名称,回测按非 ST 判断涨跌停", exc_info=True)
        return "none"
    if names.empty:
        return "none"
    for ts, a, b in names.loc[names["is_st"], ["ts_code", "start_date", "end_date"]].itertuples(index=False):
        q = quotes.get(ts[:6])
        if q:
            lo = "" if a != a or a is None else str(a)[:10]
            hi = "9999" if b != b or b is None else str(b)[:10]
            for d, e in q.items():
                if lo <= d <= hi:
                    e["is_st"] = True
    return src


def _floor_lot(shares: float, ratio: float, lot: int = 100) -> float:
    """复权股数向下取到真实整手。ratio = 复权价 / 原始价,真实股数 = 复权股数 × ratio。"""
    return int(shares * ratio / lot + 1e-6) * lot / ratio


def _trade_row(dt, code, name, action, shares, price, ratio, **extra) -> dict:
    """成交记录按当时的真实股数和真实价格写(持仓内部用复权股数,金额相同)。"""
    return {"date": dt, "code": code, "name": name, "action": action,
            "shares": int(round(shares * ratio)), "price": round(price / ratio, 2), **extra}


# 参数扫描(P13 性能 4 的简化版):同一次扫描里各组参数共用一份读进来的行情 / 交易日 / 评分 / 排除名单,
# 不再每组重读。只在 run_parameter_scan 里打开;回测过程不修改这些数据(只读),共用是安全的。
_SCAN_MEMO: contextvars.ContextVar[Optional[dict]] = contextvars.ContextVar("bt_scan_memo", default=None)


def _memo(key, fn):
    m = _SCAN_MEMO.get()
    if m is None:
        return fn()
    if key not in m:
        m[key] = fn()
    return m[key]


def run_backtest(
    days: int = 90,
    top_n: int = 5,
    lookback: int = 20,
    pos_style: str = "equal",
    strategy: str = "composite",
    min_score: float = 50,
    rebalance: str = "weekly",
    apply_costs: bool = True,
    apply_t1: bool = True,
    combination_id: Optional[int] = None,
    apply_slippage_cost: bool = True,
    apply_limit_rules: bool = True,
    ml_horizon: Optional[int] = None,
    benchmark_mode: str = "equal",
    sector_window: int = 5,
    exec_mode: str = "next_open",  # "next_open"（默认 T+1 开盘）| "close"（legacy 当日收盘）
    initial_cash: float = 100_000.0,
    commission_override: float | None = None,   # 覆盖佣金率（回测专用）
    slippage_override: float | None = None,     # 覆盖滑点
    stamp_tax_override: float | None = None,    # 覆盖印花税
    risk_free_rate: float = 0.02,               # 年化无风险利率，Sharpe 用
    universe: str = "all",                      # all | csi300 | csi500 | csi800 | csi1000(按当时成分,P10)
    end_date: Optional[str] = None,             # 回测截止日 YYYY-MM-DD(默认今天;walk-forward 训练窗用)
    volume_cap_pct: Optional[float] = None,     # P18:单只一天最多买到当日成交额的比例(如 0.1);默认关
    impact_k: Optional[float] = None,           # P18:平方根冲击系数(如 0.5);默认关
) -> dict:
    """主回测入口。strategy: composite|turtle|sector_rotation|momentum|..."""
    strategy = normalize_strategy_id(strategy)
    bench_mode = (benchmark_mode or "equal").lower()
    if strategy == "index_enhance" and bench_mode == "equal":
        bench_mode = "csi300"
    score_strategy = effective_v5_strategy(strategy)
    end_date = date.fromisoformat(str(end_date)[:10]) if end_date else date.today()
    buffer_days = max(days + lookback + 30, 120)
    start_date = end_date - timedelta(days=int(buffer_days * 1.5))
    start_str, end_str = start_date.strftime("%Y-%m-%d"), end_date.strftime("%Y-%m-%d")

    from services.research_quotes import use_arctic

    arctic = use_arctic()  # AFR_RESEARCH_ENGINE=arctic:行情改从 ArcticDB 取(D7 第 1 批)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    def _load_dates():
        if arctic:
            from services.research_quotes import arctic_trade_dates

            all_dates = arctic_trade_dates(start_str, end_str)
        else:
            all_dates = [
                r["trade_date"]
                for r in conn.execute(
                    """SELECT DISTINCT trade_date FROM stock_daily_quotes
                       WHERE trade_date BETWEEN ? AND ? ORDER BY trade_date""",
                    (start_str, end_str),
                ).fetchall()
            ]
        return all_dates

    all_dates = _memo(("dates", arctic, start_str, end_str), _load_dates)
    if len(all_dates) < lookback + 10:
        conn.close()
        return {"error": f"数据不足，需至少{lookback + 10}个交易日"}

    dates = all_dates[-days:] if len(all_dates) >= days else all_dates

    def _load_quotes():
        quotes: Dict[str, Dict[str, dict]] = {}
        # 幸存者偏差:股票池加回窗口内退市的股票(以前只用 is_active=1,退市股整段消失,回测偏乐观)
        delisted: set[str] = set()
        if arctic:
            if BACKTEST_INCLUDE_DELISTED:
                from services.research_quotes import arctic_delisted_codes, stock_codes

                delisted = set(arctic_delisted_codes(start_str, end_str, stock_codes(True)))
            quotes = _arctic_backtest_quotes(start_str, end_str, extra_codes=sorted(delisted))
        else:
            inactive = (
                {r[0] for r in conn.execute("SELECT code FROM stocks WHERE is_active = 0").fetchall()}
                if BACKTEST_INCLUDE_DELISTED else set()
            )
            universe_sql = "" if BACKTEST_INCLUDE_DELISTED else "s.is_active = 1 AND "
            qcols = "q.close, q.volume, q.high, q.low"
            try:
                info = conn.execute("PRAGMA table_info(stock_daily_quotes)").fetchall()
                names = {r[1] for r in info}
                if "open" in names:
                    qcols += ", q.open"
                if "change_pct" in names:
                    qcols += ", q.change_pct"
                if "is_suspended" in names:
                    qcols += ", q.is_suspended"
                if "amount" in names:
                    qcols += ", q.amount"
                if "high" not in names:
                    qcols = "q.close, q.volume"
                if "low" not in names and "q.low" in qcols:
                    qcols = qcols.replace(", q.low", "")
            except sqlite3.OperationalError:
                qcols = "q.close, q.volume"

            for r in conn.execute(
                f"""SELECT s.code, q.trade_date, {qcols}
                   FROM stock_daily_quotes q JOIN stocks s ON q.stock_id = s.id
                   WHERE {universe_sql}q.trade_date BETWEEN ? AND ?
                   ORDER BY q.trade_date""",
                (start_str, end_str),
            ).fetchall():
                entry = {
                    "close": float(r["close"] or 0),
                    "volume": float(r["volume"] or 0),
                }
                if "open" in r.keys():
                    entry["open"] = float(r["open"] or r["close"] or 0)
                if "high" in r.keys():
                    entry["high"] = float(r["high"] or r["close"] or 0)
                if "low" in r.keys():
                    entry["low"] = float(r["low"] or r["close"] or 0)
                if "change_pct" in r.keys():
                    entry["change_pct"] = float(r["change_pct"] or 0)
                if "is_suspended" in r.keys():
                    entry["is_suspended"] = int(r["is_suspended"] or 0)
                if "amount" in r.keys():
                    entry["amount"] = float(r["amount"] or 0)
                quotes.setdefault(r["code"], {})[r["trade_date"]] = entry
            if inactive:
                # 和 ArcticDB 分支同口径:只补窗口里停止交易的(最后一个有行情的日子早于窗口最后一个交易日)
                end_day = max((max(v) for v in quotes.values() if v), default="")
                for c in inactive:
                    if c in quotes and max(quotes[c]) >= end_day:
                        quotes.pop(c)
                delisted = {c for c in inactive if c in quotes}
        return quotes, delisted, mark_st(quotes)

    quotes, delisted, st_names_from = _memo(("quotes", arctic, start_str, end_str, BACKTEST_INCLUDE_DELISTED), _load_quotes)

    name_map = {
        r["code"]: r["name"]
        for r in conn.execute("SELECT code, name FROM stocks").fetchall()
    }
    industry_map = {
        r["code"]: (r["industry_sw"] or "")
        for r in conn.execute("SELECT code, industry_sw FROM stocks").fetchall()
    }
    # 退市股在窗口里最后一个交易日:持有到这天之后按最后收盘价卖出(不再一直挂在持仓里占着资金)
    delisted_last = {c: max(quotes[c]) for c in delisted if quotes.get(c)}

    score_snap: Dict[str, Dict[str, float]] = {}
    dividend_snap: Dict[str, Dict[str, float]] = {}
    eligible_snap: Dict[str, Dict[str, float]] = {}  # 反转策略:当时能不能选(质量分 / 一票否决)
    factor_factor_id: Optional[str] = None
    strategy_label = strategy
    score_spec = resolve_score_spec(score_strategy)
    v5_switch: dict = {}  # 记录本次回测生效的 V5 开关(技术面用法 / 排除条件),写进结果
    exclude_kinds = v5_exclude_kinds() if score_strategy == "composite" else set()
    if exclude_kinds:
        v5_switch["exclude"] = sorted(exclude_kinds)
        v5_switch["excluded_per_rebalance"] = []

    if strategy == "factor_combination" or combination_id:
        from services.factor_combinations import get_combination, load_factor_score_snap

        if not combination_id:
            conn.close()
            return {"error": "factor_combination 需 combination_id"}
        combo = get_combination(combination_id)
        if not combo:
            conn.close()
            return {"error": f"合成方案 #{combination_id} 不存在"}
        factor_factor_id = combo.get("output_factor_id")
        if not factor_factor_id:
            conn.close()
            return {"error": "方案尚未 materialize，请先保存并计算合成因子"}
        score_snap = load_factor_score_snap(factor_factor_id, start_str, end_str, conn)
        strategy_label = f"combo#{combination_id}:{factor_factor_id}"
        conn.close()
        if not score_snap:
            return {"error": f"合成因子 {factor_factor_id} 无历史数据"}
    elif strategy.upper().startswith("F") and strategy[1:].isdigit():
        from services.factor_combinations import load_factor_score_snap

        factor_factor_id = strategy.upper()
        score_snap = load_factor_score_snap(factor_factor_id, start_str, end_str, conn)
        strategy_label = factor_factor_id
        conn.close()
        if not score_snap:
            return {"error": f"因子 {factor_factor_id} 无历史数据"}
    elif strategy == "ml_pred":
        from services.ml_gate import is_ml_predictions_approved
        if not is_ml_predictions_approved():
            conn.close()
            return {"error": "ml_pred 需通过 OOS 指标门控（或 AFR_QLIB_PREDICTIONS_APPROVED=true 强制放行）"}
        from config import ML_DEFAULT_HORIZON
        from services.ml_predictions import model_version_for_horizon

        ml_h = ml_horizon if ml_horizon is not None else ML_DEFAULT_HORIZON
        mv = model_version_for_horizon(ml_h)
        conn_ml = sqlite3.connect(DB_PATH)
        conn_ml.row_factory = sqlite3.Row
        for r in conn_ml.execute(
            """SELECT s.code, mp.pred_date, mp.score
               FROM ml_predictions mp JOIN stocks s ON mp.stock_id = s.id
               WHERE s.is_active = 1 AND mp.model_version=?
               ORDER BY mp.pred_date""",
            (mv,),
        ).fetchall():
            score_snap.setdefault(r["code"], {})[r["pred_date"]] = float(r["score"])
        conn_ml.close()
        conn.close()
        if not score_snap:
            return {"error": "无 ML 预测数据，请先运行 qlib train 或 seed-demo"}
    elif strategy == "momentum":
        conn.close()
        strategy_label = "动量因子"
    elif strategy == "volume_stability":
        conn.close()
        strategy_label = "量能平稳"
    elif strategy == "low_volatility":
        conn.close()
        strategy_label = "低波动(候选)"
    elif strategy == "turtle":
        conn.close()
        strategy_label = "海龟交易"
    elif strategy == "sector_rotation":
        conn.close()
        strategy_label = "行业轮动"
    elif strategy == "dividend_defensive":
        dividend_snap = load_dividend_yield_snap(conn, start_str, end_str)
        conn.close()
        strategy_label = "红利防御"
        if not dividend_snap:
            return {"error": "红利防御回测无股息率快照，请先同步 valuation_snapshots"}
    elif strategy == "reversal":
        eligible_snap = _memo(("reversal_ok", start_str, end_str),
                              lambda: load_reversal_eligible_snap(conn, start_str, end_str))
        conn.close()
        strategy_label = "反转策略"
        if not eligible_snap:
            return {"error": "反转策略要看质量分,这段时间没有质量分历史"}
    elif strategy == "dual_ma":
        # 金叉股里按 V5 综合分排序(同模拟盘);综合分历史缺的日子按代码顺序
        _cspec = resolve_score_spec("composite")
        if _cspec:
            score_snap = _memo(("score", "composite", start_str, end_str),
                               lambda: load_score_snap_range(conn, _cspec, start_str, end_str))
        conn.close()
        strategy_label = "双均线"
    elif score_spec:
        if score_strategy == "composite" and v5_tech_mode() != "asis":
            # AFR_V5_TECH_MODE:历史综合分按同一技术面用法重算,和线上选股一致
            score_snap, v5_switch["tech_mode_rows"] = _memo(
                ("score_mode", v5_tech_mode(), start_str, end_str),
                lambda: load_composite_snap_mode(conn, start_str, end_str, v5_tech_mode()),
            )
            v5_switch["tech_mode"] = v5_tech_mode()
        else:
            score_snap = _memo(("score", score_strategy, start_str, end_str),
                               lambda: load_score_snap_range(conn, score_spec, start_str, end_str))
        strategy_label = "指数增强" if strategy == "index_enhance" else score_spec.label
        conn.close()
        if not score_snap:
            return {"error": f"策略 {strategy} 无 V5 评分历史"}
    else:
        conn.close()
        return {"error": f"未知策略: {strategy}"}

    use_factor_scores = bool(factor_factor_id) or strategy in (
        "ml_pred",
        "factor_combination",
    ) or bool(score_spec)
    _base_commission = commission_override if commission_override is not None else BACKTEST_COMMISSION
    commission_rate = _base_commission if apply_costs else 0.0
    _slippage = slippage_override if slippage_override is not None else SLIPPAGE
    _stamp_tax = stamp_tax_override if stamp_tax_override is not None else STAMP_TAX
    # 统一成本模型(P11):佣金含最低佣金、过户费双向、印花税仅卖出;不计成本时费用全为 0
    cm = cost_model(
        "cn_a",
        commission_rate=commission_override,
        slippage=slippage_override,
        stamp_tax_rate=stamp_tax_override,
    )
    if not apply_costs:
        cm = cm.without_costs()
    from services.backtest_exec import ExecTracker

    ex = ExecTracker(quotes=quotes, dates=dates, cm=cm, slippage=_slippage, apply_slippage=apply_slippage_cost,
                     volume_cap_pct=volume_cap_pct or None, impact_k=impact_k or None)
    rebalance_map = {"daily": 1, "weekly": 5, "monthly": 20}
    rebalance_every = rebalance_map.get(rebalance, 5)

    from services.backtest_universe import UNIVERSES, load_membership, normalize_universe

    universe = normalize_universe(universe)
    membership = None
    if universe != "all":
        try:
            membership = load_membership(universe, dates[0], dates[-1])
        except Exception as e:  # noqa: BLE001
            return {"error": f"读取{UNIVERSES[universe][2]}历史成分失败:{str(e)[:80]}"}
        if not membership or not membership.members(dates[0]):
            return {"error": f"没有{UNIVERSES[universe][2]}在 {dates[0]} 之前的成分数据(ArcticDB index_weight 未导入?)"}

    def _in_universe(avail: dict, day) -> dict:
        if membership is None or not day:
            return avail
        m = membership.members(day)
        return {c: v for c, v in avail.items() if c in m}

    benchmark, benchmark_curve = None, []
    if universe != "all" and bench_mode == "index":  # 该指数本身的行情;取不到退回成分等权
        _, idx_code, idx_name = UNIVERSES[universe]
        benchmark, benchmark_curve = _compute_index_benchmark(idx_code, idx_name, dates)
    elif bench_mode == "csi300":
        benchmark, benchmark_curve = _compute_index_benchmark("sh000300", "沪深300", dates)
    if not benchmark:
        bq = quotes
        if universe != "all":  # 期初那天的成分等权买入持有
            m0 = membership.members(dates[0])
            bq = {c: q for c, q in quotes.items() if c in m0}
        benchmark = _compute_benchmark(bq, dates)
        benchmark_curve = _compute_benchmark_curve(bq, dates)
        if benchmark and universe != "all":
            benchmark["name"] = f"{UNIVERSES[universe][2]}成分等权({benchmark['name'].split('(')[-1]}"
    def _ratio(code: str, dt) -> float:
        return (quotes.get(code, {}).get(dt) or {}).get("adj_ratio", 1.0)

    cash = float(initial_cash)
    holdings: Dict[str, dict] = {}                 # shares 是复权股数(可以带小数),成交按真实整手
    daily_values: List[dict] = []
    trades: List[dict] = []

    turtle_exit_period = max(10, lookback // 2)

    use_next_open = exec_mode == "next_open"

    def _limit_quote(quote: dict, prev_close: float | None, code: str = "", dt=None) -> dict:
        """涨跌停判断用的行情。next_open 在开盘成交,看开盘价相对昨收的涨跌幅(以前看当天收盘涨跌幅)。
        昨收优先由当天 收盘 / 交易所涨跌幅 反推(价格是复权价还是原始价都对,除权日也对),没有涨跌幅再用上一行收盘。"""
        if not use_next_open or not quote:
            return quote
        op = float(quote.get("open") or 0)
        close = float(quote.get("close") or 0)
        chg = quote.get("change_pct")
        ref = None
        if chg is not None and close > 0:
            ref = close / (1 + float(chg) / 100)
        elif prev_close and prev_close > 0:
            ref = prev_close
        if op <= 0 or not ref or ref <= 0:
            return quote
        out = {**quote, "change_pct": (op - ref) / ref * 100}
        k = quote.get("adj_ratio")
        if k:                                                # 有真实价:直接和交易所的涨跌停价比(低价股四舍五入到分,按百分比会漏)
            up, down = limit_prices(round(ref / k, 2), code, dt, bool(quote.get("is_st")))
            raw = op / k
            out["at_limit"] = "" if up is None else "up" if raw >= up - 0.001 else "down" if raw <= down + 0.001 else ""
        return out

    # 每只股票最近一个有行情的收盘价:停牌期间的持仓按它估值(不按 0 计)。
    # 只用于估值/算仓位;成交仍只用当天行情(停牌日 price 取不到或被 trade_allowed 拦下)
    last_close: Dict[str, float] = {}
    prev_available: Dict[str, float] = {}
    for di, dt in enumerate(dates):
        prev_dt = dates[di - 1] if di > 0 else None
        # available: 当天收盘价,用于净值估算(close 模式下也用于出信号)
        available = {
            c: quotes[c][dt]["close"]
            for c in quotes
            if dt in quotes[c] and quotes[c][dt]["close"] > 0
        }
        # 出信号的时点:next_open 在当天开盘成交,只能用前一交易日收盘后已知的数据出信号。
        # 以前用当天收盘算信号、当天开盘成交,等于开盘前就知道当天涨跌(偷看当天),追涨类策略被大幅高估。
        # 算仓位用的持仓市值也按信号时点(前一交易日收盘)估。
        if use_next_open:
            sig_di, sig_dt, sig_available = di - 1, prev_dt, prev_available
            sizing_close = dict(last_close)
        else:
            sig_di, sig_dt, sig_available = di, dt, available
            sizing_close = last_close
        prev_available = available
        last_close.update(available)
        # exec_prices: 实际成交价（next_open 模式用开盘价，fallback close）
        if use_next_open:
            exec_prices = {
                c: (quotes[c][dt].get("open") or quotes[c][dt]["close"])
                for c in available
            }
        else:
            exec_prices = dict(available)
        # prev_close 用于 trade_allowed 内补算 change_pct
        prev_closes: dict[str, float] = {}
        if prev_dt:
            for c in quotes:
                if prev_dt in quotes[c] and quotes[c][prev_dt]["close"] > 0:
                    prev_closes[c] = quotes[c][prev_dt]["close"]

        for code in [c for c in holdings if c in delisted_last and delisted_last[c] < dt]:
            px = last_close.get(code, 0.0)
            shares = holdings[code]["shares"]
            proceeds = shares * px
            if apply_costs and proceeds > 0:
                proceeds -= cm.sell_fees(proceeds)
            cash += proceeds
            ex.on_trade("sell", code, dt, shares, px, px)
            trades.append(_trade_row(dt, code, name_map.get(code, ""), "SELL", shares, px, _ratio(code, delisted_last[code]), reason="delisted"))
            del holdings[code]

        if strategy == "turtle" and holdings:
            for code in list(holdings.keys()):
                h = holdings[code]
                if apply_t1 and h.get("buy_date") == dt:
                    continue
                if not turtle_should_exit(
                    quotes.get(code, {}),
                    dates,
                    sig_di,
                    exit_period=turtle_exit_period,
                    stop_price=h.get("stop_price"),
                    stop_only=True,
                ):
                    continue
                quote = quotes.get(code, {}).get(dt, {})
                if apply_limit_rules and quote and not trade_allowed("sell", _limit_quote(quote, prev_closes.get(code), code, dt), prev_closes.get(code), code=code, trade_date=dt):
                    continue
                price = exec_prices.get(code, available.get(code, 0))
                if price <= 0:
                    continue
                shares = h["shares"]
                exec_price = ex.sell_px(code, sig_di, price, shares * price)
                proceeds = shares * exec_price
                if apply_costs:
                    proceeds -= cm.sell_fees(proceeds)
                cash += proceeds
                ex.on_trade("sell", code, dt, shares, price, exec_price)
                trades.append(_trade_row(dt, code, name_map.get(code, ""), "SELL", shares, exec_price, _ratio(code, dt), reason="turtle_exit"))
                del holdings[code]

        min_di = lookback if strategy in ("momentum", "volume_stability", "low_volatility", "turtle") else 1
        if strategy == "dividend_defensive":
            min_di = 60
        elif strategy in ("dual_ma", "reversal"):
            min_di = 20

        if strategy == "turtle" and sig_di >= min_di:
            day_scores = compute_backtest_day_scores(
                strategy=strategy,
                quotes=quotes,
                dates=dates,
                di=sig_di,
                dt=sig_dt,
                available=_in_universe(sig_available, sig_dt),
                score_snap=score_snap,
                industry_map=industry_map,
                lookback=lookback,
                min_score=min_score,
                sector_window=sector_window,
                use_factor_scores=use_factor_scores,
                dividend_snap=dividend_snap or None,
                top_n=top_n,
                eligible_snap=eligible_snap or None,
            )
            ranked = sorted(day_scores.items(), key=lambda x: -x[1])
            slots = max(0, top_n - len(holdings))
            candidates = [c for c, sc in ranked if sc >= min_score and c not in holdings][:slots]
            if candidates:
                total_investable = cash + sum(
                    holdings.get(c, {}).get("shares", 0) * sizing_close.get(c, 0) for c in holdings
                )
                slot_val = total_investable / top_n if top_n else total_investable
                for code in candidates:
                    quote = quotes.get(code, {}).get(dt, {})
                    if apply_limit_rules and quote and not trade_allowed("buy", _limit_quote(quote, prev_closes.get(code), code, dt), prev_closes.get(code), code=code, trade_date=dt):
                        continue
                    price = exec_prices.get(code, available.get(code, 0))
                    if price <= 0:
                        continue
                    exec_price = ex.buy_px(code, sig_di, price, slot_val)
                    k = _ratio(code, dt)
                    diff = _floor_lot(slot_val / exec_price, k)
                    if diff <= 0:
                        ex.skip("unaffordable_lot", slot_val)
                        continue
                    diff = ex.cap_buy(code, dt, diff, exec_price, k)
                    if diff <= 0:
                        continue
                    cost = diff * exec_price
                    cost += cm.buy_fees(cost)
                    if cost > cash:
                        diff = cm.max_affordable_shares(cash, exec_price / k) / k
                        cost = diff * exec_price + cm.buy_fees(diff * exec_price)
                    if diff > 0 and cost <= cash:
                        cash -= cost
                        ex.on_trade("buy", code, dt, diff, price, exec_price)
                        atr = turtle_atr(quotes.get(code, {}), dates, sig_di, period=lookback)
                        holdings[code] = {
                            "shares": diff,
                            "cost": exec_price,
                            "buy_date": dt,
                            "entry_price": exec_price,
                            "stop_price": round(exec_price - 2 * atr, 4) if atr and atr > 0 else None,
                        }
                        trades.append(_trade_row(dt, code, name_map.get(code, ""), "BUY", diff, exec_price, _ratio(code, dt), reason="turtle_entry"))
        elif di % rebalance_every == 0 and sig_di >= min_di:
            day_scores = compute_backtest_day_scores(
                strategy=strategy,
                quotes=quotes,
                dates=dates,
                di=sig_di,
                dt=sig_dt,
                available=_in_universe(sig_available, sig_dt),
                score_snap=score_snap,
                industry_map=industry_map,
                lookback=lookback,
                min_score=min_score,
                sector_window=sector_window,
                use_factor_scores=use_factor_scores,
                dividend_snap=dividend_snap or None,
                top_n=top_n,
                eligible_snap=eligible_snap or None,
            )

            if exclude_kinds:
                # AFR_V5_EXCLUDE:同线上,当天股票池里高波动 / 量能乱各最差 20% 不选(截至信号日的行情)
                bad = _memo(
                    ("excl", sig_dt, tuple(sorted(exclude_kinds)), universe, exec_mode, start_str, end_str),
                    lambda: backtest_excluded_codes(
                        quotes, dates, sig_di, list(_in_universe(sig_available, sig_dt)), exclude_kinds
                    ),
                )
                v5_switch["excluded_per_rebalance"].append(len(bad))
                day_scores = {c: v for c, v in day_scores.items() if c not in bad}
            ranked = sorted(day_scores.items(), key=lambda x: -x[1])
            selected = [c for c, _ in ranked[:top_n]]

            for code in list(holdings.keys()):
                if code not in selected:
                    if apply_t1 and holdings[code].get("buy_date") == dt:
                        continue
                    quote = quotes.get(code, {}).get(dt, {})
                    if apply_limit_rules and quote and not trade_allowed("sell", _limit_quote(quote, prev_closes.get(code), code, dt), prev_closes.get(code), code=code, trade_date=dt):
                        continue
                    price = exec_prices.get(code, available.get(code, 0))
                    if price <= 0:
                        continue
                    shares = holdings[code]["shares"]
                    exec_price = ex.sell_px(code, sig_di, price, shares * price)
                    proceeds = shares * exec_price
                    if apply_costs:
                        proceeds -= cm.sell_fees(proceeds)
                    cash += proceeds
                    ex.on_trade("sell", code, dt, shares, price, exec_price)
                    trades.append(_trade_row(dt, code, name_map.get(code, ""), "SELL", shares, exec_price, _ratio(code, dt)))
                    del holdings[code]

            if selected:
                total_investable = cash + sum(
                    holdings.get(c, {}).get("shares", 0) * sizing_close.get(c, 0) for c in holdings
                )
                if pos_style == "weighted":
                    total_w = sum(day_scores[c] for c in selected)
                    weights = {
                        c: day_scores[c] / total_w if total_w else 1 / len(selected) for c in selected
                    }
                else:
                    weights = {c: 1 / len(selected) for c in selected}

                for code in selected:
                    quote = quotes.get(code, {}).get(dt, {})
                    target_val = total_investable * weights[code]
                    if apply_limit_rules and quote and not trade_allowed("buy", _limit_quote(quote, prev_closes.get(code), code, dt), prev_closes.get(code), code=code, trade_date=dt):
                        if code not in holdings:
                            ex.skip("limit", target_val)
                        continue
                    price = exec_prices.get(code, available.get(code, 0))
                    if price <= 0:
                        continue
                    current = holdings.get(code, {}).get("shares", 0)
                    exec_price = ex.buy_px(code, sig_di, price, max(0.0, target_val - current * price))
                    k = _ratio(code, dt)
                    target_shares = _floor_lot(target_val / exec_price, k)
                    if target_shares == 0 and current == 0 and target_val > 0:
                        ex.skip("unaffordable_lot", target_val)
                    diff = target_shares - current
                    if target_shares > 0:                    # 送转后持仓可能带零头:加减仓只动整手,清仓才全卖
                        diff = _floor_lot(abs(diff), k) * (1 if diff > 0 else -1)
                    if diff > 0:
                        diff = ex.cap_buy(code, dt, diff, exec_price, k)
                    if diff > 0:
                        cost = diff * exec_price
                        cost += cm.buy_fees(cost)
                        if cost > cash:
                            short = diff
                            diff = cm.max_affordable_shares(cash, exec_price / k) / k
                            cost = diff * exec_price + cm.buy_fees(diff * exec_price)
                            ex.skip("cash", (short - diff) * exec_price)
                        if diff > 0 and cost <= cash:
                            cash -= cost
                            ex.on_trade("buy", code, dt, diff, price, exec_price)
                            if code in holdings:
                                old = holdings[code]
                                total_sh = old["shares"] + diff
                                avg = (old["shares"] * old["cost"] + diff * exec_price) / total_sh
                                pos = {
                                    "shares": total_sh,
                                    "cost": avg,
                                    "buy_date": old.get("buy_date"),
                                }
                                if strategy == "turtle":
                                    pos["stop_price"] = old.get("stop_price")
                                    pos["entry_price"] = old.get("entry_price", avg)
                                holdings[code] = pos
                            else:
                                pos = {"shares": diff, "cost": exec_price, "buy_date": dt}
                                if strategy == "turtle":
                                    atr = turtle_atr(quotes.get(code, {}), dates, sig_di, period=lookback)
                                    pos["entry_price"] = exec_price
                                    pos["stop_price"] = (
                                        round(exec_price - 2 * atr, 4) if atr and atr > 0 else None
                                    )
                                holdings[code] = pos
                            trades.append(_trade_row(dt, code, name_map.get(code, ""), "BUY", diff, exec_price, _ratio(code, dt)))
                    elif diff < 0:
                        if apply_t1 and holdings[code].get("buy_date") == dt:
                            continue
                        if apply_limit_rules and quote and not trade_allowed("sell", _limit_quote(quote, prev_closes.get(code), code, dt), prev_closes.get(code), code=code, trade_date=dt):
                            continue
                        sell_sh = -diff
                        # 卖出用卖出方向的滑点(原先误用了买入价)
                        sell_px = ex.sell_px(code, sig_di, price, sell_sh * price)
                        proceeds = sell_sh * sell_px
                        if apply_costs:
                            proceeds -= cm.sell_fees(proceeds)
                        cash += proceeds
                        ex.on_trade("sell", code, dt, sell_sh, price, sell_px)
                        holdings[code]["shares"] -= sell_sh
                        if holdings[code]["shares"] <= 1e-6:
                            del holdings[code]
                        trades.append(_trade_row(dt, code, name_map.get(code, ""), "SELL", sell_sh, sell_px, _ratio(code, dt)))

        hold_val = sum(holdings.get(c, {}).get("shares", 0) * last_close.get(c, 0) for c in holdings)
        daily_values.append(
            {"date": dt, "value": round(cash + hold_val, 2), "cash": round(cash, 2), "holdings": len(holdings)}
        )

    # 最后一天停牌的持仓也按最近收盘价展示(原先回退到成本价)
    current_holdings = _build_holdings(holdings, last_close, name_map)
    result = _calc_metrics(
        daily_values,
        dates,
        trades,
        days,
        top_n,
        lookback,
        pos_style,
        rebalance_every,
        benchmark,
        current_holdings,
        strategy_label,
        apply_costs,
        apply_t1,
        benchmark_curve,
        combination_id=combination_id,
        commission_rate=commission_rate,
        benchmark_mode=bench_mode,
        exec_mode=exec_mode,
        initial_cash=initial_cash,
        risk_free_rate=risk_free_rate,
    )
    if isinstance(result, dict) and "error" not in result:
        result["universe"] = universe
        snap_start = (_snap_first_date(score_snap if (use_factor_scores or strategy == "dual_ma") else None)
                      or _snap_first_date(dividend_snap) or _snap_first_date(eligible_snap))
        execd = ex.summary(daily_values, top_n, initial_cash, result.get("final_value") or initial_cash)
        result["execution"] = execd
        result["params"]["st_names_from"] = st_names_from   # none = 没有历史名称,ST 的 5% 涨跌停没生效
        from services.mc_bootstrap import monte_carlo
        from services.overfit_stats import returns_from_values

        result["monte_carlo"] = monte_carlo(returns_from_values([d["value"] for d in daily_values]))
        if snap_start and dates and snap_start > dates[0]:
            # 评分 / 快照历史晚于回测起点:之前的调仓日没有可用分数,空仓或少持仓(不再用之后的分数补)
            result["score_history_start"] = snap_start
        if membership is not None:
            result["universe_periods"] = len([d for d in membership.periods if dates[0] <= d <= dates[-1]]) + 1
        if v5_switch:
            ex = v5_switch.pop("excluded_per_rebalance", None)
            if ex is not None:
                v5_switch["excluded_avg"] = round(sum(ex) / len(ex), 1) if ex else 0
            result["v5_switch"] = v5_switch
    from services.beta_health import attach_meta

    result = attach_meta(result)
    if isinstance(result, dict) and result.get("score_history_start") and isinstance(result.get("meta"), dict):
        tail = ("金叉股按代码顺序选,没有综合分排序" if strategy == "dual_ma" else "空仓或少持仓")
        result["meta"].setdefault("warnings", []).append(
            f"评分历史从 {result['score_history_start']} 开始,回测起点 {dates[0]} 到这天之前没有可用分数({tail})")
    return result


def _snap_first_date(snap) -> Optional[str]:
    """code -> {date: value} 快照里最早的日期。"""
    if not snap:
        return None
    firsts = [min(v) for v in snap.values() if v]
    return min(firsts) if firsts else None


def run_parameter_scan(
    days: int = 90,
    top_n_list: Optional[List[int]] = None,
    min_score_list: Optional[List[float]] = None,
    strategy: str = "composite",
    end_date: Optional[str] = None,
) -> dict:
    """简单参数网格搜索(end_date 给了就只用那天及以前的数据)。"""
    top_n_list = top_n_list or [3, 5, 8]
    # 反转策略的最低分是"至少跌了百分之几",不是 0–100 分
    min_score_list = min_score_list or ([0, 10, 20, 30] if strategy == "reversal" else [45, 50, 55, 60])
    results = []
    token = _SCAN_MEMO.set({})  # 各组共用一份数据(以前每组重读行情和评分)
    try:
        runs = [(tn, ms, run_backtest(days=days, top_n=tn, min_score=ms, strategy=strategy, end_date=end_date))
                for tn in top_n_list for ms in min_score_list]
    finally:
        _SCAN_MEMO.reset(token)
    ok = [(tn, ms, r) for tn, ms, r in runs if "error" not in r]
    for tn, ms, r in ok:
        results.append({
            "top_n": tn,
            "min_score": ms,
            "total_return_pct": r["total_return_pct"],
            "sharpe": r["sharpe"],
            "max_drawdown_pct": r["max_drawdown_pct"],
        })
    results.sort(key=lambda x: -x["sharpe"])
    from services.beta_health import attach_meta

    return attach_meta({"strategy": strategy, "days": days, "results": results[:20], "best": results[0] if results else None,
                        "overfit": _scan_overfit(ok, results[0] if results else None, top_n_list, min_score_list)})


def _scan_overfit(ok: list, best: Optional[dict], top_n_list: list, min_score_list: list) -> Optional[dict]:
    """D29.1:各组日收益 → DSR / PBO / 有效试验数 / 参数平台得分。最优组与结果表一致(按引擎夏普排序的第一名)。"""
    if not ok or not best:
        return None
    from services import overfit_stats as ofs

    R, _ = ofs.returns_matrix([r.get("daily_values") or [] for _, _, r in ok])
    if R.shape[0] < 2:
        return None
    keys = [(tn, ms) for tn, ms, _ in ok]
    b = keys.index((best["top_n"], best["min_score"]))
    grid = {k: float(r["sharpe"] or 0) for k, (_, _, r) in zip(keys, ok)}
    return ofs.scan_overfit(R, b, grid, [list(top_n_list), list(min_score_list)])


def _psr_of(daily_values: list[dict]) -> Optional[float]:
    from services import overfit_stats as ofs

    p = ofs.psr(ofs.returns_from_values([d["value"] for d in daily_values]))
    return None if p is None else round(p, 3)


def rolling_segments(daily_values: list[dict], window: int, step: int, max_windows: int = 8) -> list[dict]:
    """把一条连续净值按 [i·step, i·step + window] 切成互不相同的窗口(P13:以前每个窗口都是同一段)。"""
    out = []
    for k in range(max_windows):
        seg = daily_values[k * step: k * step + window + 1]
        if len(seg) < window + 1:
            break
        start_v, end_v = seg[0]["value"], seg[-1]["value"]
        out.append({"period": f"{seg[0]['date']}~{seg[-1]['date']}",
                    "return_pct": round((end_v / start_v - 1) * 100 if start_v else 0, 2)})
    return out


def run_rolling_backtest(
    window: int = 60,
    step: int = 20,
    top_n: int = 5,
    min_score: float = 50,
    strategy: str = "composite",
    stop_loss: float = -0.10,
    take_profit: float = 0.30,
    max_windows: int = 8,
) -> dict:
    """滚动窗口回测:跑一次覆盖 window + step·(max_windows − 1) 个交易日的连续回测,净值按窗口切段
    (各窗口起点相差 step 天、长度 window 天;窗口收益含从上一段带过来的持仓)。"""
    t0 = time.time()
    r = run_backtest(
        days=window + step * (max_windows - 1) + 1,
        top_n=top_n,
        min_score=min_score,
        strategy=strategy,
        rebalance="weekly",
    )
    if "error" in r:
        return r
    window_results = rolling_segments(r.get("daily_values") or [], window, step, max_windows)

    if not window_results:
        return {"error": "数据不足，无法滚动回测"}

    returns = [w["return_pct"] for w in window_results]
    win_rate = sum(1 for x in returns if x > 0) / len(returns) * 100
    avg_ret = sum(returns) / len(returns)
    std_ret = math.sqrt(sum((x - avg_ret) ** 2 for x in returns) / max(len(returns) - 1, 1))
    max_dd = -abs(float(r.get("max_drawdown_pct") or 0))  # 窗口互相重叠,不能连乘;用整条连续净值的最大回撤

    from services.beta_health import attach_meta

    return attach_meta(
        {
            "params": {
                "window": window,
                "step": step,
                "top_n": top_n,
                "min_score": min_score,
                "strategy": strategy,
                "stop_loss": stop_loss,
                "take_profit": take_profit,
                "engine": "unified",
            },
            "windows": len(window_results),
            "win_rate": round(win_rate, 1),
            "avg_return": round(avg_ret, 2),
            "sharpe": round(avg_ret / std_ret * math.sqrt(252 / max(step, 1)), 2) if std_ret else 0,
            "max_drawdown": round(max_dd, 2),
            "window_results": window_results,
            "psr": _psr_of(r.get("daily_values") or []),  # D29.1:整条连续净值夏普 > 0 的概率
            "duration_ms": round((time.time() - t0) * 1000),
        }
    )


def _recent_trade_dates(n: int) -> list[str]:
    """最近 n 个交易日(和 run_backtest 同一来源)。"""
    end = date.today()
    start = end - timedelta(days=max(int(n * 1.6) + 30, 180))  # 和 run_backtest 的回看下限一致(行情没更新到今天时也取得到)
    from services.research_quotes import use_arctic

    if use_arctic():
        from services.research_quotes import arctic_trade_dates

        ds = arctic_trade_dates(start.strftime("%Y-%m-%d"), end.strftime("%Y-%m-%d"))
    else:
        conn = sqlite3.connect(DB_PATH)
        try:
            ds = [r[0] for r in conn.execute(
                "SELECT DISTINCT trade_date FROM stock_daily_quotes WHERE trade_date BETWEEN ? AND ? ORDER BY trade_date",
                (start.strftime("%Y-%m-%d"), end.strftime("%Y-%m-%d")))]
        finally:
            conn.close()
    return list(ds)[-n:]


def warmup_days(strategy: str, lookback: int = 20) -> int:
    """回测开头几天不交易(和 run_backtest 里 min_di 一致):动量 / 量能 / 低波 / 海龟要先攒 lookback 天,红利 60,双均线 / 反转 20。"""
    key = normalize_strategy_id(strategy)
    if key == "dividend_defensive":
        return 60
    if key in ("dual_ma", "reversal"):
        return 20
    if key in ("momentum", "volume_stability", "low_volatility", "turtle"):
        return lookback
    return 0


def run_walk_forward(
    train_days: int = 60,
    test_days: int = 20,
    top_n: int = 5,
    strategy: str = "composite",
) -> dict:
    """Walk-forward:训练窗(截止到测试窗前一个交易日)扫参数选最优,测试窗(最近 test_days 个交易日)从空仓重跑验证。
    P13:以前训练窗是最近 train_days 天、测试跑 train_days + test_days 天,测试把训练整段包在里面,没有样本外。"""
    ds = _recent_trade_dates(test_days + 1)
    if len(ds) < test_days + 1:
        return {"error": "交易日不足,无法切分训练 / 测试窗"}
    train_end, test_start = ds[0], ds[1]
    scans = run_parameter_scan(days=train_days, strategy=strategy, end_date=train_end)
    best = scans.get("best")
    if not best:
        return {"error": "Walk-forward 训练窗参数扫描无结果"}
    warm = warmup_days(strategy)  # 测试窗前补预热天数(这几天空仓不交易),否则 20 天测试窗动量类一笔不交易
    test = run_backtest(
        days=test_days + warm,
        top_n=best["top_n"],
        min_score=best["min_score"],
        strategy=strategy,
    )
    if "error" in test:
        return test
    from services.beta_health import attach_meta

    dv = (test.get("daily_values") or [])[warm:]
    if len(dv) >= 2 and dv[0].get("value"):
        test["total_return_pct"] = round((dv[-1]["value"] / dv[0]["value"] - 1) * 100, 2)
    return attach_meta(
        {
            "train_days": train_days,
            "test_days": test_days,
            "train_end": train_end,
            "test_period": f"{dv[0]['date']}~{dv[-1]['date']}" if dv else f"{test_start}~",
            "best_params": best,
            "test_return_pct": test.get("total_return_pct"),
            "test_sharpe": test.get("sharpe"),
            "test_max_drawdown_pct": test.get("max_drawdown_pct"),
            "in_sample_scan": scans.get("results", [])[:5],
            "in_sample_overfit": scans.get("overfit"),  # D29.1:训练窗里挑参数的过拟合统计
        }
    )


BACKTEST_RUNS_KEEP = 500  # 只留最近这么多条(每条含净值序列,约几十 KB)


def _ensure_backtest_runs_table(conn: sqlite3.Connection) -> None:
    conn.execute("""
        CREATE TABLE IF NOT EXISTS backtest_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at TEXT NOT NULL,
            params_json TEXT NOT NULL,
            result_json TEXT NOT NULL
        )
    """)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(backtest_runs)")}
    if "run_type" not in cols:
        conn.execute("ALTER TABLE backtest_runs ADD COLUMN run_type TEXT DEFAULT 'single'")
    if "meta_json" not in cols:
        conn.execute("ALTER TABLE backtest_runs ADD COLUMN meta_json TEXT")


_GIT_COMMIT: list = []


def _git_commit() -> str | None:
    if not _GIT_COMMIT:
        try:
            import subprocess

            out = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True,
                                 timeout=5, cwd=os.path.dirname(os.path.abspath(__file__)))
            _GIT_COMMIT.append(out.stdout.strip() or None)
        except Exception:
            _GIT_COMMIT.append(None)
    return _GIT_COMMIT[0]


def backtest_run_meta() -> dict:
    """复现信息:代码版本 + 数据口径开关 + 回测口径开关。"""
    from config import BACKTEST_INCLUDE_DELISTED, IC_ENTRY_LAG

    meta = {
        "git_commit": _git_commit(),
        "research_engine": os.getenv("AFR_RESEARCH_ENGINE", "sqlite"),
        "factor_engine": os.getenv("AFR_FACTOR_ENGINE", "sqlite"),
        "live_engine": os.getenv("AFR_LIVE_ENGINE", "sqlite"),
        "include_delisted": BACKTEST_INCLUDE_DELISTED,
        "ic_entry_lag": IC_ENTRY_LAG,
    }
    try:
        from services import arctic_store as st

        last = st.last_date(st.DAILY, st.get_library(st.LIB_CN, create=False))
        meta["arctic_daily_last"] = str(last)[:10] if last is not None else None
    except Exception:
        meta["arctic_daily_last"] = None
    return meta


def save_backtest_run(params: dict, result: dict, run_type: str = "single", meta: dict | None = None,
                      db_path: str | None = None) -> dict:
    """保存一次回测(摘要指标 + 净值序列,不存逐笔成交)。超过 BACKTEST_RUNS_KEEP 条删最旧的。"""
    keep_out = {"trades", "drawdowns", "positions_log", "rebalance_log"}
    slim = {k: v for k, v in result.items() if k not in keep_out}
    from db_util import connect_db

    conn = connect_db(write=True, path=db_path)
    try:
        _ensure_backtest_runs_table(conn)
        now = datetime.now().isoformat(timespec="seconds")
        cur = conn.execute(
            "INSERT INTO backtest_runs (created_at, params_json, result_json, run_type, meta_json) VALUES (?,?,?,?,?)",
            (now, json.dumps(params, ensure_ascii=False, default=str), json.dumps(slim, ensure_ascii=False, default=str),
             run_type, json.dumps(meta if meta is not None else backtest_run_meta(), ensure_ascii=False, default=str)),
        )
        rid = cur.lastrowid
        conn.execute("DELETE FROM backtest_runs WHERE id <= ?", (rid - BACKTEST_RUNS_KEEP,))
        conn.commit()
    finally:
        conn.close()
    return {"id": rid, "created_at": now}


def _summary_metrics(run_type: str, res: dict) -> dict:
    if run_type == "walkforward":
        return {"total_return_pct": res.get("test_return_pct"), "sharpe": res.get("test_sharpe")}
    if run_type == "rolling":  # 各窗口平均收益 / 窗口收益序列的年化 Sharpe
        return {"total_return_pct": res.get("avg_return"), "sharpe": res.get("sharpe")}
    if run_type == "scan":
        best = res.get("best") if isinstance(res.get("best"), dict) else {}
        return {"total_return_pct": best.get("total_return_pct"), "sharpe": best.get("sharpe")}
    return {"total_return_pct": res.get("total_return_pct"), "sharpe": res.get("sharpe")}


def list_backtest_runs(limit: int = 10, db_path: str | None = None) -> dict:
    from db_util import connect_db

    conn = connect_db(path=db_path)
    try:
        _ensure_backtest_runs_table(conn)
        rows = conn.execute(
            "SELECT id, created_at, params_json, result_json, run_type FROM backtest_runs ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
    finally:
        conn.close()
    runs = []
    for r in rows:
        params = json.loads(r["params_json"])
        res = json.loads(r["result_json"])
        rt = r["run_type"] or "single"
        runs.append({"id": r["id"], "created_at": r["created_at"], "run_type": rt, "params": params,
                     "strategy": params.get("strategy"), **_summary_metrics(rt, res)})
    return {"runs": runs}


def get_backtest_run(run_id: int, db_path: str | None = None) -> dict:
    from db_util import connect_db

    conn = connect_db(path=db_path)
    try:
        _ensure_backtest_runs_table(conn)
        r = conn.execute("SELECT * FROM backtest_runs WHERE id=?", (run_id,)).fetchone()
    finally:
        conn.close()
    if not r:
        return {"error": f"回测记录 {run_id} 不存在"}
    return {"id": r["id"], "created_at": r["created_at"], "run_type": r["run_type"] or "single",
            "params": json.loads(r["params_json"]), "result": json.loads(r["result_json"]),
            "meta": json.loads(r["meta_json"]) if r["meta_json"] else None}


def _compute_benchmark_curve(quotes: dict, dates: List[str]) -> List[dict]:
    """等权买入持有基准每日净值"""
    if len(dates) < 2:
        return []
    valid = [c for c in quotes if dates[0] in quotes[c]]
    if len(valid) < 3:
        return []
    per = 100_000 / len(valid)
    shares = {c: per / quotes[c][dates[0]]["close"] for c in valid if quotes[c][dates[0]]["close"] > 0}
    # 停牌 / 退市后按最后收盘价计(以前当天没行情就按 0 计,停牌日净值凭空下跌)
    last = {c: quotes[c][dates[0]]["close"] for c in shares}
    curve = []
    for dt in dates:
        for c in shares:
            q = quotes[c].get(dt)
            if q and q["close"] > 0:
                last[c] = q["close"]
        val = sum(shares[c] * last[c] for c in shares)
        curve.append({"date": dt, "value": round(val, 2)})
    return curve


def _compute_index_benchmark(
    index_code: str, index_name: str, dates: List[str]
) -> tuple[Optional[dict], List[dict]]:
    """沪深300 等指数买入持有基准。"""
    if len(dates) < 2:
        return None, []
    try:
        from services.market_index import fetch_index_kline

        data = fetch_index_kline(index_code, days=max(len(dates) + 30, 120))
        kline = {str(b["date"]): float(b["close"]) for b in (data.get("kline") or []) if b.get("close")}
    except Exception:
        return None, []

    aligned = [(d, kline[d]) for d in dates if d in kline and kline[d] > 0]
    if len(aligned) < 2:
        return None, []

    start_price = aligned[0][1]
    end_price = aligned[-1][1]
    curve = [
        {"date": d, "value": round(100_000 * px / start_price, 2)}
        for d, px in aligned
    ]
    return (
        {
            "name": index_name,
            "code": index_code,
            "return_pct": round((end_price / start_price - 1) * 100, 2),
        },
        curve,
    )


def _compute_benchmark(quotes: dict, dates: List[str]) -> Optional[dict]:
    if len(dates) < 2:
        return None
    # 起始日有行情的都算(以前要求首尾两天都有行情,把期间退市 / 最后一天停牌的股票排除了 —— 幸存者偏差);
    # 期末按窗口内最后一个收盘价计
    valid = [c for c in quotes if dates[0] in quotes[c] and quotes[c][dates[0]]["close"] > 0]
    if len(valid) < 3:
        return None
    per = 100_000 / len(valid)
    end_val = 0.0
    lo, hi = dates[0], dates[-1]
    for code in valid:
        sp = quotes[code][dates[0]]["close"]
        ep = next(
            (quotes[code][d]["close"] for d in sorted(quotes[code], reverse=True)
             if lo <= d <= hi and quotes[code][d]["close"] > 0),
            sp,
        )
        end_val += per * ep / sp
    return {
        "name": f"等权基准({len(valid)}只)",
        "return_pct": round((end_val / 100_000 - 1) * 100, 2),
    }


def _build_holdings(holdings: dict, available: dict, name_map: dict) -> List[dict]:
    raw = []
    total_hv = 0.0
    for code, h in holdings.items():
        price = available.get(code, h["cost"])
        mv = h["shares"] * price
        total_hv += mv
        raw.append(
            {
                "code": code,
                "name": name_map.get(code, ""),
                "shares": int(round(h["shares"])),          # 前复权以最后一天为基准,最后一天复权股数 = 真实股数
                "price": round(price, 2),
                "value": round(mv, 2),
                "pnl_pct": round((price / h["cost"] - 1) * 100, 1) if h["cost"] else 0,
            }
        )
    for h in raw:
        h["weight_pct"] = round(h["value"] / total_hv * 100, 1) if total_hv > 0 else 0
    return raw


def _calc_metrics(
    daily_records,
    dates,
    trades,
    days,
    top_n,
    lookback,
    pos_style,
    rebalance_every,
    benchmark,
    current_holdings,
    strategy_label,
    apply_costs,
    apply_t1,
    benchmark_curve=None,
    combination_id: Optional[int] = None,
    commission_rate: float = BACKTEST_COMMISSION,
    benchmark_mode: str = "equal",
    exec_mode: str = "next_open",
    initial_cash: float = 100_000.0,
    risk_free_rate: float = 0.02,
):
    final_val = daily_records[-1]["value"] if daily_records else initial_cash
    returns = [
        (daily_records[i]["value"] / daily_records[i - 1]["value"] - 1)
        for i in range(1, len(daily_records))
    ]
    rf_daily = (1 + risk_free_rate) ** (1 / 252) - 1
    avg_ret = sum(returns) / len(returns) if returns else 0
    std_ret = math.sqrt(sum((x - avg_ret) ** 2 for x in returns) / len(returns)) if returns else 0
    # Sharpe：超额收益 / 波动率（减 rf）
    if std_ret > 0 and returns:
        excess_daily = [r - rf_daily for r in returns]
        avg_excess = sum(excess_daily) / len(excess_daily)
        sharpe = avg_excess / std_ret * math.sqrt(252)
    else:
        sharpe = 0.0
    # Information Ratio：相对 benchmark 日超额 / 跟踪误差
    information_ratio = None
    if benchmark_curve and len(benchmark_curve) >= 2:
        bm_vals = {r["date"]: r["value"] for r in benchmark_curve}
        bm_rets = []
        for i in range(1, len(daily_records)):
            d_cur = daily_records[i]["date"]
            d_pre = daily_records[i - 1]["date"]
            if d_cur in bm_vals and d_pre in bm_vals and bm_vals[d_pre] > 0:
                bm_rets.append(bm_vals[d_cur] / bm_vals[d_pre] - 1)
        if len(bm_rets) == len(returns) and len(returns) > 1:
            active = [r - b for r, b in zip(returns, bm_rets)]
            avg_a = sum(active) / len(active)
            std_a = math.sqrt(sum((x - avg_a) ** 2 for x in active) / len(active))
            information_ratio = round(avg_a / std_a * math.sqrt(252), 2) if std_a > 0 else None

    peak = daily_records[0]["value"] if daily_records else initial_cash
    peak_date = daily_records[0]["date"] if daily_records else ""
    max_dd, max_dd_s, max_dd_e = 0, "", ""
    drawdowns = []
    for r in daily_records:
        v = r["value"]
        if v > peak:
            peak = v
            peak_date = r["date"]
        dd = (peak - v) / peak if peak > 0 else 0
        drawdowns.append({"date": r["date"], "drawdown_pct": round(dd * 100, 2)})
        if dd > max_dd:
            max_dd, max_dd_s, max_dd_e = dd, peak_date, r["date"]

    td = max(len(returns), 1)
    ann_ret = ((final_val / initial_cash) ** (252 / td) - 1) * 100
    ann_vol = std_ret * math.sqrt(252) * 100 if std_ret else 0
    calmar = ann_ret / (max_dd * 100) if max_dd > 0 else 0
    win_rate = sum(1 for r in returns if r > 0) / len(returns) * 100 if returns else 0

    monthly = {}
    for i, r in enumerate(returns):
        m = daily_records[i + 1]["date"][:7]
        monthly[m] = monthly.get(m, 1) * (1 + r)

    excess = None
    if benchmark:
        excess = round((final_val / initial_cash - 1) * 100 - benchmark["return_pct"], 2)

    # T+1 模型：dates[0] 无成交（warmup），有效交易日少 1
    warmup_days = 1 if exec_mode == "next_open" else 0
    effective_trading_days = max(len(dates) - warmup_days, 1)

    return {
        "params": {
            "days": days,
            "top_n": top_n,
            "lookback": lookback,
            "pos_style": pos_style,
            "strategy": strategy_label,
            "combination_id": combination_id,
            "rebalance": f"每{rebalance_every}天",
            "costs": apply_costs,
            "commission": commission_rate,
            "min_commission": cost_model("cn_a").min_commission if apply_costs else 0.0,
            "transfer_fee": cost_model("cn_a").transfer_fee_rate if apply_costs else 0.0,
            "slippage": SLIPPAGE,
            "cost_config": "trading_costs.yaml",
            "t1": apply_t1,
            "engine": "unified",
            "benchmark_mode": benchmark_mode,
            "exec_model": exec_mode,
            "warmup_days": warmup_days,
            "effective_trading_days": effective_trading_days,
            "monthly_method": "compound_daily_in_month",
        },
        "start_value": initial_cash,
        "final_value": round(final_val, 2),
        "total_return_pct": round((final_val / initial_cash - 1) * 100, 2),
        "annualized_return_pct": round(ann_ret, 2),
        "annualized_vol_pct": round(ann_vol, 2),
        "max_drawdown_pct": round(max_dd * 100, 2),
        "max_drawdown_period": f"{max_dd_s} ~ {max_dd_e}",
        "sharpe": round(sharpe, 2),
        "information_ratio": information_ratio,
        "risk_free_rate": risk_free_rate,
        "calmar": round(calmar, 2),
        "win_rate_pct": round(win_rate, 1),
        "trade_count": len(trades),
        "daily_values": daily_records,
        "drawdowns": drawdowns,
        "monthly_returns": {m: round((v - 1) * 100, 2) for m, v in monthly.items()},
        "recent_trades": trades[-20:],
        "current_holdings": current_holdings,
        "benchmark": benchmark,
        "benchmark_curve": benchmark_curve or [],
        "excess_return_pct": excess,
        "factor_contrib": {"策略": strategy_label},
    }
