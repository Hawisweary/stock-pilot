"""模拟盘统一引擎(D5):一套记账逻辑 + 市场规则插件。纯内存计算,不碰数据库、不取行情。

- MarketRules:一个市场的规则(币种、手数、T+N、费用、涨跌停),从 trading_costs.yaml 读。加市场 = 加一段配置 + 必要时一个涨跌停函数
- Account:一个账户(只属于一个市场),现金 + 按买入日分批的持仓。买 / 卖 / 除权分红都在这里算
- risk_check:风控纯函数,输入账户、价格和设置,输出 接受 / 拒绝(附原因)
- rebalance:把账户调到目标名单,只算不取数;A 股、美股走同一段代码
- replay:把成交流水重放成账户,用来对账和审计

现在的 A 股模拟盘仍走 portfolio_svc,这里先和它对账(scripts/paper_reconcile.py),对上以后再换过来。
口径照抄 portfolio_svc.trade / corporate_actions:现金每笔后四舍五入到分,成本价含买入费用、保留 4 位,卖出先进先出。
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from typing import Callable, Iterable, Optional

from services.trading_costs import CostModel, cost_model, limit_prices, load_config


@dataclass(frozen=True)
class MarketRules:
    market: str
    currency: str
    t_plus: int
    cost: CostModel
    limits: Optional[Callable] = None          # (昨收, 代码, 日期, 是否 ST) → (涨停价, 跌停价);None = 没有涨跌停

    @property
    def lot(self) -> int:
        return max(1, self.cost.lot_size)

    def blocked(self, action: str, code: str, price: float, prev_close: Optional[float], day: str, is_st: bool = False,
                band: Optional[tuple] = None) -> Optional[str]:
        """涨停买不进、跌停卖不出;差 1 分钱以内也算(同 trade_pricing.check_limit);没有涨跌停的市场永远返回 None。
        band:行情直接给的 (涨停价, 跌停价),优先于按昨收推算。"""
        if not self.limits or not (band or prev_close):
            return None
        up, down = band or self.limits(prev_close, code, day, is_st)
        if action == "buy" and up and price >= up - 0.01:
            return "涨停，买不进"
        if action == "sell" and down and price <= down + 0.01:
            return "跌停，卖不出"
        return None


CURRENCY = {"cn_a": "CNY", "us": "USD"}
MARKET_NAME = {"cn_a": "A 股", "us": "美股"}
OPEN_MARKETS = ("cn_a",)                       # 现在能建账户的市场;美股等 D1 有评分和策略再开


def rules(market: str) -> MarketRules:
    c = load_config().get(market)
    if not c or market not in CURRENCY:
        raise ValueError(f"没有这个市场的规则：{market}")
    return MarketRules(market, CURRENCY[market], int(c["t_plus"]), cost_model(market), limit_prices if c.get("price_limits") else None)


@dataclass
class Lot:
    code: str
    shares: int
    cost: float
    day: str


@dataclass(frozen=True)
class Fill:
    action: str
    code: str
    shares: int
    price: float
    day: str
    cash_delta: float
    fee: float = 0.0
    tax: float = 0.0


class Rejected(ValueError):
    """这笔单按规则不能成交;消息就是原因。"""


@dataclass
class Account:
    rules: MarketRules
    cash: float
    lots: list[Lot] = field(default_factory=list)

    # ── 查询 ──
    def shares(self, code: str) -> int:
        return sum(x.shares for x in self.lots if x.code == code)

    def sellable(self, code: str, day: str) -> int:
        """T+1 市场当天买的不能卖。"""
        return sum(x.shares for x in self.lots if x.code == code and (self.rules.t_plus == 0 or x.day < day))

    def positions(self) -> dict[str, dict]:
        out: dict[str, dict] = {}
        for x in self.lots:
            p = out.setdefault(x.code, {"shares": 0, "amount": 0.0, "buy_date": x.day})
            p["shares"] += x.shares
            p["amount"] += x.shares * x.cost
            p["buy_date"] = min(p["buy_date"], x.day)
        return {c: {"shares": p["shares"], "avg_cost": round(p["amount"] / p["shares"], 3), "buy_date": p["buy_date"]} for c, p in out.items()}

    def value(self, prices: dict[str, float]) -> float:
        """总资产。没有价格的按成本算,不当成 0。"""
        return round(self.cash + sum(x.shares * (prices.get(x.code) or x.cost) for x in self.lots), 2)

    # ── 成交 ──
    def buy(self, code: str, shares: int, price: float, day: str) -> Fill:
        """现金不够时减到买得起的最多整手;一手都买不起才拒绝。"""
        self._check_order(shares, price)
        if shares % self.rules.lot:
            raise Rejected(f"数量须为 {self.rules.lot} 的整数倍")
        delta, fee, tax = self.rules.cost.split(shares * price, "buy")
        if -delta > self.cash:
            shares = self.rules.cost.max_affordable_shares(self.cash, price)
            if shares < self.rules.lot:
                raise Rejected("资金不足")
            delta, fee, tax = self.rules.cost.split(shares * price, "buy")
        self._book_buy(code, shares, price, day, delta)
        return Fill("BUY", code, shares, price, day, delta, fee, tax)

    def sell(self, code: str, shares: int, price: float, day: str) -> Fill:
        self._check_order(shares, price)
        can, held = self.sellable(code, day), self.shares(code)
        if shares % self.rules.lot and shares % self.rules.lot != can % self.rules.lot:   # 零股要一次卖掉,可以和整手一起
            raise Rejected(f"数量须为 {self.rules.lot} 的整数倍，零股要一次卖掉")
        if shares > can:
            raise Rejected(f"T+{self.rules.t_plus}：今天可卖 {can} 股" if held >= shares else f"持仓不足（持有 {held} 股）")
        delta, fee, tax = self.rules.cost.split(shares * price, "sell")
        self._book_sell(code, shares, day, delta)
        return Fill("SELL", code, shares, price, day, delta, fee, tax)

    def corporate_action(self, code: str, ex_day: str, cash_per_share: float = 0.0, ratio: float = 0.0) -> list[Fill]:
        """除权除息:除权日之前买的才有。ratio = 每股送转多少股。"""
        mine = [x for x in self.lots if x.code == code and x.day < ex_day]
        before, added = sum(x.shares for x in mine), 0
        for x in mine:
            add = math.floor(x.shares * ratio + 1e-9) if ratio > 0 else 0
            if add:
                x.cost = round(x.cost * x.shares / (x.shares + add), 4)
                x.shares += add
                added += add
        out, cash = [], round(before * cash_per_share, 2)
        if cash > 0:
            self.cash += cash
            out.append(Fill("DIVIDEND", code, before, cash_per_share, ex_day, cash))
        if added:
            out.append(Fill("BONUS", code, added, ratio, ex_day, 0.0))
        return out

    # ── 记账 ──
    @staticmethod
    def _check_order(shares: int, price: float) -> None:
        if shares <= 0 or not price or price <= 0:
            raise Rejected("数量和价格须大于 0")

    def _book_buy(self, code: str, shares: int, price: float, day: str, delta: float, cost: Optional[CostModel] = None) -> None:
        amount = shares * price
        self.cash = round(self.cash + delta, 2)
        self.lots.append(Lot(code, shares, round((amount + (cost or self.rules.cost).buy_fees(amount)) / shares, 4), day))

    def _book_sell(self, code: str, shares: int, day: str, delta: float) -> None:
        left = shares
        for x in sorted((x for x in self.lots if x.code == code and (self.rules.t_plus == 0 or x.day < day)), key=lambda x: x.day):
            take = min(left, x.shares)
            x.shares -= take
            left -= take
        self.lots = [x for x in self.lots if x.shares > 0]
        self.cash = round(self.cash + delta, 2)


def risk_check(acct: Account, code: str, shares: int, price: float, prices: dict[str, float],
               max_weight_pct: float = 30, min_cash_pct: float = 5, others: Optional[dict[str, float]] = None) -> Optional[str]:
    """买单的风控:单只上限、最低现金。通过返回 None,否则返回原因。和 portfolio_svc._check_buy_risk 同口径。
    others:算"买完后占比"时其他持仓用的价,不给就用 prices。"""
    total = acct.value(prices)
    if total <= 0:
        return None
    left = acct.cash + acct.rules.cost.split(shares * price, "buy")[0]
    if left < total * min_cash_pct / 100:
        return f"风控：现金须保留至少 {min_cash_pct:g}%"
    others = prices if others is None else others
    mine = (acct.shares(code) + shares) * price
    after = left + sum(x.shares * (others.get(x.code) or 0) for x in acct.lots if x.code != code) + mine
    if after > 0 and mine / after * 100 > max_weight_pct + 0.01:
        return f"风控：单票权重不得超过 {max_weight_pct:g}%"
    return None


@dataclass
class Prices:
    """一次调仓用到的全部价格,都是没加滑点的原始价。"""
    trade: dict[str, float]                                 # 成交价;没有 = 停牌
    mark: Callable[[str], dict[str, float]]                 # 算总资产用的价;参数是用在哪一步:trim / topup / risk:<代码>
    size: Optional[dict[str, float]] = None                 # 算买多少股用的价,不给就用成交价
    prev_close: dict[str, float] = field(default_factory=dict)
    band: dict[str, tuple] = field(default_factory=dict)    # 行情直接给的 (涨停价, 跌停价);没有就按昨收推算
    others: Callable[[str], Optional[dict[str, float]]] = lambda code: None   # 风控算占比时其他持仓用的价


def order(acct: Account, action: str, code: str, shares: int, day: str, px: Prices, *, max_weight_pct: float = 30,
          min_cash_pct: float = 5, skip_risk: bool = False, is_st: bool = False) -> Fill:
    """下一笔单:停牌 → 涨跌停 → 滑点 → 现金 → 风控 → 成交。不能成交抛 Rejected。"""
    r, raw = acct.rules, px.trade.get(code)
    if not raw or raw <= 0:
        raise Rejected("停牌或没有行情")
    if why := r.blocked(action, code, raw, px.prev_close.get(code), day, is_st, px.band.get(code)):
        raise Rejected(why)
    if action == "sell":
        return acct.sell(code, shares, round(r.cost.sell_price(raw), 4), day)
    price = round(r.cost.buy_price(raw), 4)
    if -r.cost.split(shares * price, "buy")[0] > acct.cash:
        shares = r.cost.max_affordable_shares(acct.cash, price)
        if shares < r.lot:
            raise Rejected("资金不足")
    if not skip_risk and (why := risk_check(acct, code, shares, price, px.mark(f"risk:{code}"), max_weight_pct, min_cash_pct, px.others(code))):
        raise Rejected(why)
    return acct.buy(code, shares, price, day)


def target_weights(targets: list[tuple[str, float]], style: str, max_weight_pct: float) -> dict[str, float]:
    total = sum(sc for _, sc in targets)
    if style == "weighted" and total > 0:
        w = {c: sc / total for c, sc in targets}
    else:
        w = {c: 1 / len(targets) for c, _ in targets}
    return {c: min(x, max_weight_pct / 100) for c, x in w.items()}


def rebalance(acct: Account, targets: list[tuple[str, float]], day: str, px: Prices, *, style: str = "equal", trim_to_target: bool = False,
              max_weight_pct: float = 30, min_cash_pct: float = 5, keep: Iterable[str] = (), st: Iterable[str] = ()) -> tuple[list[Fill], list[dict]]:
    """把账户调到目标名单,和 portfolio_svc.build_from_top_n 同口径。直接改 acct。→ (成交, 没做成的和原因)

    ① 不在名单里的清仓 → ② 超重的减(trim_to_target:减到目标权重;否则只在超过单只上限时减到上限)→ ③ 欠配的补。keep:这次不许卖的。
    """
    r, keep, st = acct.rules, set(keep), set(st)
    size = px.trade if px.size is None else px.size
    fills: list[Fill] = []
    skipped: list[dict] = []
    weights = target_weights(targets, style, max_weight_pct) if targets else {}
    cap = max_weight_pct / 100
    skip = lambda code, why: skipped.append({"code": code, "reason": why})  # noqa: E731
    round_lot = lambda n: max(0, int(n / r.lot) * r.lot)  # noqa: E731

    def do(action: str, code: str, n: int) -> None:
        try:
            fills.append(order(acct, action, code, n, day, px, max_weight_pct=max_weight_pct, min_cash_pct=min_cash_pct, is_st=code in st))
        except Rejected as e:
            skip(code, str(e))

    bought_today = lambda code: r.t_plus > 0 and any(x.code == code and x.day == day for x in acct.lots)  # noqa: E731
    held = list(acct.positions())
    for code in held:
        if code in weights:
            continue
        if bought_today(code) or code in keep:
            skip(code, "今天买的，明天才能卖" if bought_today(code) else "还没到最短持有天数")
            continue
        do("sell", code, acct.shares(code))

    total = acct.value(px.mark("trim"))
    for code in [c for c in held if c in weights]:
        p, n = size.get(code), acct.shares(code)
        limit = weights[code] if trim_to_target else cap
        if not p or total <= 0 or n * p / total <= limit + 1e-6:
            continue
        cut = min(round_lot(n - round_lot(int(total * limit / p))), acct.sellable(code, day))
        if cut >= r.lot and not bought_today(code):
            do("sell", code, cut)

    total = acct.value(px.mark("topup"))
    for code, _ in targets:
        p = size.get(code)
        if not p or p <= 0:
            skip(code, "停牌或没有行情")
            continue
        have, fee = acct.shares(code), 1 + r.cost.commission_rate
        gap = total * weights[code] - have * p
        if gap >= p * r.lot * fee:
            n = round_lot(int(gap / (p * fee)))
        elif have:                                   # 已经持有、只差不到一手:不动
            continue
        elif p * r.lot > cap * total + 1e-6:
            skip(code, "一手就超过单只上限")
            continue
        else:
            n = r.lot
        do("buy", code, n)
    return fills, skipped


def _old_cost(r: MarketRules) -> list[CostModel]:
    """以前用过的费率。A 股 2026-11-20(P11)以前:没有最低佣金和过户费。"""
    return [replace(r.cost, min_commission=0.0, transfer_fee_rate=0.0)] if r.market == "cn_a" else []


def replay(rows: Iterable[dict], market: str, initial_cash: float) -> tuple[Account, list[dict]]:
    """按流水顺序重放。每笔的费用用现在的费率重算,对不上再试以前用过的费率,都对不上才算问题;现金按流水里记的变动走。
    → (账户, 问题列表)。问题:卖超、T+1、负现金、不是整手、费用哪套费率都对不上。"""
    r = rules(market)
    acct, issues = Account(r, float(initial_cash)), []
    for x in rows:
        if x["cash_delta"] is None:                       # 手工备注(/journal),不动现金和持仓
            continue
        act, code, n, px, day = str(x["action"]).upper(), x["code"], int(x["shares"]), float(x["price"]), x["trade_date"]
        delta = float(x["cash_delta"])
        bad = lambda kind, detail="": issues.append({"id": x.get("id"), "day": day, "code": code, "action": act, "kind": kind, "detail": detail})  # noqa: E731,B023
        cost = None
        if act in ("BUY", "SELL"):
            cost = next((c for c in (r.cost, *_old_cost(r)) if abs(c.split(n * px, act.lower())[0] - delta) <= 0.015), None)
            if cost is None:
                bad("费用对不上", f"{delta - r.cost.split(n * px, act.lower())[0]:+.2f}")
        if act == "BUY":
            if n % r.lot:
                bad("不是整手", str(n))
            acct._book_buy(code, n, px, day, delta, cost)
        elif act == "SELL":
            can, held = acct.sellable(code, day), acct.shares(code)
            if n > held:
                bad("卖超", f"持有 {held},卖 {n}")
            elif n > can:
                bad("当天买的当天卖", f"可卖 {can},卖 {n}")
            acct._book_sell(code, n, day if n <= can else "9999", delta)
        elif act == "BONUS":
            acct.corporate_action(code, day, ratio=px)
        elif act == "DIVIDEND":
            acct.cash = round(acct.cash + delta, 2)
        else:
            bad("不认识的动作")
            continue
        if acct.cash < -0.005:
            bad("现金变负", f"{acct.cash:.2f}")
    return acct, issues
