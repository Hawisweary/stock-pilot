"""回测成交层(P18 + D29.2):成交价、成交量上限、冲击成本、费用分项和资金利用诊断。

两个可选项都默认关;都关时成交价和原来完全一样(price × (1 ± 固定滑点)),现有回测结果不变。
  - volume_cap_pct:单只股票一天最多买到当日成交额(元)的这个比例,买不满的部分不成交(记次数和金额)
  - impact_k:平方根冲击,额外滑点 = k × 前 20 日日收益波动率 × √(下单额 / 前 20 日日均成交额)。
    只用决策日之前的数据;k 没有用真实成交校准过,结果里标"未校准的估计"
成交额只用 amount(元),不用 volume(SQLite 里股、手混用,见 P18 第 1 项核实)。
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Optional

ADV_WINDOW = 20


@dataclass
class ExecTracker:
    quotes: dict
    dates: list
    cm: object                       # trading_costs.CostModel(不计成本时已是 without_costs)
    slippage: float
    apply_slippage: bool
    volume_cap_pct: Optional[float] = None
    impact_k: Optional[float] = None
    _memo: dict = field(default_factory=dict)
    fees: dict = field(default_factory=lambda: {"commission_transfer": 0.0, "stamp_tax": 0.0, "slippage": 0.0,
                                                "impact": 0.0})
    skips: dict = field(default_factory=lambda: {"unaffordable_lot": [0, 0.0], "limit": [0, 0.0],
                                                 "volume_cap": [0, 0.0], "cash": [0, 0.0]})
    participation: list = field(default_factory=list)
    traded_value: float = 0.0
    amount_missing: int = 0

    # ── 行情统计(决策日之前) ──
    def _adv_vol(self, code: str, di: int) -> tuple[Optional[float], Optional[float]]:
        key = (code, di)
        if key in self._memo:
            return self._memo[key]
        q = self.quotes.get(code, {})
        lo = max(0, di - ADV_WINDOW)
        amts, closes = [], []
        for d in self.dates[lo:di]:
            r = q.get(d)
            if r:
                if r.get("amount"):
                    amts.append(r["amount"])
                if r.get("close"):
                    closes.append(r["close"])
        adv = sum(amts) / len(amts) if len(amts) >= 5 else None
        rets = [b / a - 1 for a, b in zip(closes, closes[1:]) if a > 0]
        if len(rets) >= 5:
            m = sum(rets) / len(rets)
            vol = math.sqrt(sum((x - m) ** 2 for x in rets) / (len(rets) - 1))
        else:
            vol = None
        self._memo[key] = (adv, vol)
        return adv, vol

    def impact(self, code: str, di: int, order_value: float) -> float:
        if not self.impact_k or order_value <= 0:
            return 0.0
        adv, vol = self._adv_vol(code, di)
        if not adv or vol is None:
            return 0.0
        return self.impact_k * vol * math.sqrt(order_value / adv)

    # ── 成交价 ──
    def buy_px(self, code: str, di: int, price: float, order_value: float = 0.0) -> float:
        slip = self.slippage if self.apply_slippage else 0.0
        return price * (1 + slip + self.impact(code, di, order_value))

    def sell_px(self, code: str, di: int, price: float, order_value: float = 0.0) -> float:
        slip = self.slippage if self.apply_slippage else 0.0
        return price * (1 - slip - self.impact(code, di, order_value))

    # ── 成交量上限 ──
    def cap_buy(self, code: str, dt: str, shares: float, exec_price: float, ratio: float = 1.0) -> float:
        """shares / exec_price 是复权口径;ratio = 复权价 / 原始价,上限按真实整手取。"""
        if not self.volume_cap_pct or shares <= 0:
            return shares
        amt = (self.quotes.get(code, {}).get(dt) or {}).get("amount")
        if not amt:
            self.amount_missing += 1
            return shares
        lot = max(1, int(getattr(self.cm, "lot_size", 100)))
        max_sh = int(amt * self.volume_cap_pct / exec_price * ratio / lot) * lot / ratio
        if shares > max_sh:
            self.skip("volume_cap", (shares - max_sh) * exec_price)
            return max(0, max_sh)
        return shares

    # ── 记账 ──
    def skip(self, reason: str, value: float) -> None:
        s = self.skips.setdefault(reason, [0, 0.0])
        s[0] += 1
        s[1] += max(0.0, float(value))

    def on_trade(self, action: str, code: str, dt: str, shares: int, raw_price: float, exec_price: float) -> None:
        if shares <= 0:
            return
        gross = shares * exec_price
        self.traded_value += gross
        _, fee, tax = self.cm.split(gross, "buy" if action == "buy" else "sell")
        self.fees["commission_transfer"] += fee
        self.fees["stamp_tax"] += tax
        slip = self.slippage if self.apply_slippage else 0.0
        self.fees["slippage"] += shares * raw_price * slip
        self.fees["impact"] += max(0.0, abs(exec_price - raw_price) - raw_price * slip) * shares
        amt = (self.quotes.get(code, {}).get(dt) or {}).get("amount")
        if amt:
            self.participation.append(gross / amt)

    # ── 汇总 ──
    def summary(self, daily_values: list, top_n: int, start_value: float, final_value: float) -> dict:
        total_fees = sum(self.fees.values())
        gross_pnl = (final_value - start_value) + total_fees
        part = sorted(self.participation)

        def q(p):
            return round(part[min(len(part) - 1, int(p * len(part)))] * 100, 3) if part else None

        vals = [d for d in daily_values if d.get("value")]
        cash_ratio = sum(d["cash"] / d["value"] for d in vals) / len(vals) if vals else None
        hold = [d.get("holdings", 0) for d in vals]
        out = {
            "costs": {k: round(v, 2) for k, v in self.fees.items()},
            "costs_total": round(total_fees, 2),
            "costs_pct_of_start": round(total_fees / start_value * 100, 3) if start_value else None,
            "costs_over_gross_pnl": round(total_fees / gross_pnl, 3) if gross_pnl > 0 else None,
            "turnover_value": round(self.traded_value, 2),
            "idle_cash_pct_avg": round(cash_ratio * 100, 2) if cash_ratio is not None else None,
            "holdings_avg": round(sum(hold) / len(hold), 2) if hold else None,
            "top_n": top_n,
            "skipped": {k: {"count": v[0], "value": round(v[1], 2)} for k, v in self.skips.items() if v[0]},
            "participation_pct": {"p50": q(0.5), "p95": q(0.95), "max": round(part[-1] * 100, 3) if part else None,
                                  "n": len(part)},
            "options": {"volume_cap_pct": self.volume_cap_pct, "impact_k": self.impact_k},
        }
        notes = []
        if self.impact_k:
            notes.append("冲击成本是平方根模型的估计,k 未用真实成交校准")
        if self.volume_cap_pct and self.amount_missing:
            notes.append(f"{self.amount_missing} 次下单当天没有成交额数据,没加上限")
        if self.fees["commission_transfer"] == 0 and self.fees["stamp_tax"] == 0 and self.traded_value > 0:
            notes.append("没有计交易费用(关闭了成本),收益偏高")
        out["notes"] = notes
        return out
