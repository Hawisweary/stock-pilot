"""qlib 接口:初始化、按 P11 成本配置建 Exchange、把一串订单放进 qlib 撮合(D12)。只读行情,不碰业务库。

qlib 的价格是复权价、数量是复权股数(价 × 量 = 金额不变);`$factor` = 复权价 / 原始价,只用来换算真实手数。
"""
from __future__ import annotations

import logging
from typing import Iterable, NamedTuple

import pandas as pd

LIMIT_AT_OPEN = ("$limit_up_open==1", "$limit_down_open==1")     # (买不进, 卖不出)


def init(provider_uri: str) -> None:
    """kernels=1:macOS 上 qlib 的多进程会卡住不返回;要并行就开多个独立进程、各跑一批股票。"""
    import qlib

    from services.qlib_ops import OPS

    qlib.init(provider_uri=provider_uri, region="cn", kernels=1, logging_level=logging.ERROR, custom_ops=OPS)


def cost_kwargs(cm) -> dict:
    """CostModel → qlib 的 open_cost / close_cost / min_cost。

    qlib 按"开盘价 × 数量"成交,没有固定比例滑点(它的 impact_cost 是按成交占比平方的冲击),所以把滑点折进费率:
    买入多付 滑点 +(1 + 滑点)× 费率,卖出少收 滑点 +(1 − 滑点)× 费率,和自研引擎的现金流相同。
    差别只剩最低佣金:qlib 的 min_cost 卡的是总费用,自研只卡佣金;成交额 1.7 万以上两边一样。
    """
    buy = cm.commission_rate + cm.transfer_fee_rate
    sell = buy + cm.stamp_tax_rate
    s = cm.slippage
    return {"open_cost": s + (1 + s) * buy, "close_cost": s + (1 - s) * sell, "min_cost": cm.min_commission}


class Fill(NamedTuple):
    date: str
    code: str          # qlib 代码
    action: str        # BUY / SELL
    want: float        # 复权股数
    got: float
    price: float
    cost: float
    held: float        # 下单前的持仓(复权股数)


def replay(orders: pd.DataFrame, start: str, end: str, cash: float, cm, *, trade_unit: int | None = 100,
           limits: bool = True) -> tuple[pd.Series, list[Fill]]:
    """按给定顺序逐日撮合 orders(列 date、code、action、amount=复权股数、clear=清仓),开盘价成交。→ (每日净值, 成交)。

    clear=True 的卖单按 qlib 里的实际持仓全卖(除权后持仓不是整手,按股数卖会留零头)。
    trade_unit=100 时买单先就近取到真实整手:传进来的数量已经取整过一次,再让 qlib 向下取整会系统性少买。
    """
    from qlib.backtest import backtest
    from qlib.backtest.decision import Order, TradeDecisionWO
    from qlib.backtest.executor import SimulatorExecutor
    from qlib.strategy.base import BaseStrategy

    by_day = {pd.Timestamp(d): list(g[["code", "action", "amount", "clear"]].itertuples(index=False, name=None))
              for d, g in orders.groupby("date", sort=False)}
    fills: list[Fill] = []

    class Replay(BaseStrategy):
        def generate_trade_decision(self, execute_result=None):
            a, b = self.trade_calendar.get_step_time(self.trade_calendar.get_trade_step())
            pos, out = self.trade_position, []
            self.held = {}
            for c, act, q, clear in by_day.get(a.normalize(), []):
                held = self.held[c] = pos.get_stock_amount(c) if pos.check_stock(c) else 0.0
                if act == "SELL" and clear:
                    q = held or q
                elif act == "BUY" and trade_unit:
                    f = self.trade_exchange.get_factor(c, a, b)
                    if f:
                        q = round(q * f / trade_unit) * trade_unit / f
                out.append(Order(stock_id=c, amount=float(q), start_time=a, end_time=b,
                                 direction=Order.BUY if act == "BUY" else Order.SELL))
            return TradeDecisionWO(out, self)

        def post_exe_step(self, execute_result=None):
            for o, _val, cost, price in execute_result or []:
                fills.append(Fill(str(o.start_time)[:10], o.stock_id, "BUY" if o.direction == Order.BUY else "SELL",
                                  o.amount, o.deal_amount, price, cost, self.held.get(o.stock_id, 0.0)))

    from qlib.data import D

    # 传 None 会去找 SH000300(导出里没有指数),给一条全 0 的基准
    if D.calendar()[-1] <= pd.Timestamp(end):
        raise ValueError(f"qlib 撮合要用到结束日的下一个交易日,{end} 已是数据最后一天,请把 end 提前一天")
    zero = pd.Series(0.0, index=pd.DatetimeIndex(D.calendar(start_time=start, end_time=end)))
    metrics, _ = backtest(
        start_time=start, end_time=end, strategy=Replay(), account=cash, benchmark=zero,
        executor=SimulatorExecutor(time_per_step="day", generate_portfolio_metrics=True),
        exchange_kwargs={"freq": "day", "codes": sorted(orders["code"].unique()), "deal_price": "open",
                         "limit_threshold": LIMIT_AT_OPEN if limits else ("$close<0", "$close<0"),
                         "trade_unit": trade_unit, **cost_kwargs(cm)},
    )
    nav = next(iter(metrics.values()))[0]["account"]
    return nav, fills


def unfilled(fills: Iterable[Fill]) -> list[Fill]:
    return [f for f in fills if f.got <= 0]
