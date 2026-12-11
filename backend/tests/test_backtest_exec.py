"""P18 / D29.2:成交层(默认关时成交价不变、成交量上限、冲击、费用分项)、蒙特卡洛、容量判定。"""
import os
import sys

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))

from services.backtest_exec import ExecTracker  # noqa: E402
from services.mc_bootstrap import monte_carlo, stationary_bootstrap_idx  # noqa: E402
from services.trading_costs import cost_model  # noqa: E402

DATES = [f"2024-01-{d:02d}" for d in range(1, 31)]


def _quotes(amount=1e6):
    px = [10 * (1.01 if i % 2 else 0.99) ** i for i in range(30)]
    return {"A": {d: {"close": p, "amount": amount} for d, p in zip(DATES, px)}}


def test_defaults_keep_old_prices():
    ex = ExecTracker(quotes=_quotes(), dates=DATES, cm=cost_model("cn_a"), slippage=0.001, apply_slippage=True)
    assert ex.buy_px("A", 25, 10.0, 1e9) == 10.0 * 1.001
    assert ex.sell_px("A", 25, 10.0, 1e9) == 10.0 * 0.999
    assert ex.cap_buy("A", DATES[25], 10_000, 10.0) == 10_000


def test_volume_cap_and_impact():
    ex = ExecTracker(quotes=_quotes(1e6), dates=DATES, cm=cost_model("cn_a"), slippage=0.001, apply_slippage=True,
                     volume_cap_pct=0.1, impact_k=0.5)
    assert ex.cap_buy("A", DATES[25], 50_000, 10.0) == 10_000          # 上限 1e6 × 10% / 10 元
    assert ex.skips["volume_cap"][0] == 1 and np.isclose(ex.skips["volume_cap"][1], 400_000)
    imp = ex.impact("A", 25, 1e6)                                        # 下单额 = 日均成交额
    assert imp > 0 and ex.buy_px("A", 25, 10.0, 1e6) > 10.0 * 1.001
    small = ex.impact("A", 25, 1e4)
    assert np.isclose(imp / small, 10.0)                                 # √(100 倍) = 10 倍


def test_fee_breakdown():
    cm = cost_model("cn_a")
    ex = ExecTracker(quotes=_quotes(), dates=DATES, cm=cm, slippage=0.001, apply_slippage=True)
    ex.on_trade("buy", "A", DATES[25], 1000, 10.0, 10.01)
    ex.on_trade("sell", "A", DATES[26], 1000, 10.0, 9.99)
    assert ex.fees["stamp_tax"] > 0 and ex.fees["commission_transfer"] > 0
    assert np.isclose(ex.fees["slippage"], 20.0) and np.isclose(ex.fees["impact"], 0.0, atol=1e-6)
    s = ex.summary([{"value": 100.0, "cash": 50.0, "holdings": 2}], 5, 100_000, 101_000)
    assert s["idle_cash_pct_avg"] == 50.0 and s["costs_total"] > 0


def test_bootstrap_and_mc():
    rng = np.random.default_rng(0)
    idx = stationary_bootstrap_idx(500, 200, 20, rng)
    runs = (np.diff(idx, axis=1) == 1).mean()
    assert 0.9 < runs < 0.98                                             # 平均块长 20 → 约 95% 是接续
    r = rng.normal(0.0005, 0.01, 500)
    mc = monte_carlo(r, paths=500)
    assert mc["final_return_pct"]["p5"] < mc["final_return_pct"]["p50"] < mc["final_return_pct"]["p95"]
    assert monte_carlo(r, paths=500) == mc                                # 固定种子可复现
    assert monte_carlo(r[:30]) is None


def test_capacity_rule():
    import capital_scan as cs

    rows = [{"capital": 1e5, "excess_return_pct": 10.0}, {"capital": 1e6, "excess_return_pct": 9.0},
            {"capital": 1e7, "excess_return_pct": 7.0}]
    assert cs.capacity(rows, 0.2)["capacity"] == 1e7
    assert cs.capacity([{"capital": 1e5, "excess_return_pct": -1.0}], 0.2)["capacity"] is None


def test_dual_ma_day_scores_ignore_min_score_and_rank_by_composite(monkeypatch):
    """双均线:F031 是 [-1,1] 信号,不套 0–100 的 min_score;金叉股按当时综合分排序(同模拟盘)。"""
    from services import strategy_selector as ss

    sig = {"A": 1.0, "B": 1.0, "C": 0.0, "D": -1.0, "E": 1.0}
    monkeypatch.setattr(ss, "dual_ma_backtest_score", lambda series, dates, di: sig[series["code"]])
    quotes = {c: {"code": c} for c in sig}
    snap = {"A": {"2024-01-01": 40.0}, "B": {"2024-01-01": 80.0}, "E": {"2024-02-01": 99.0}}  # E 的分数在之后
    out = ss.compute_backtest_day_scores(strategy="dual_ma", quotes=quotes, dates=["2024-01-10"], di=0, dt="2024-01-10",
                                         available={c: 1.0 for c in sig}, score_snap=snap, min_score=50)
    assert set(out) == {"A", "B", "E"}
    assert sorted(out, key=lambda c: -out[c]) == ["B", "A", "E"]
