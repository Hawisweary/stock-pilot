"""D14 止损实验:触发和成交的时间、跌停顺延、连续持有不重置成本、组合减仓。"""
import numpy as np

from scripts import sizing_study as z
from scripts import stop_loss_study as sl

ONE = [(0, np.array([0]), np.array([1.0]))]


def _r(*x):
    return np.array(x, float).reshape(-1, 1)


def test_no_trigger_equals_plain_book():
    rng = np.random.default_rng(0)
    R = rng.normal(0, 0.01, (60, 6))
    plan = [(t, rng.choice(6, 3, False), np.full(3, 1 / 3)) for t in (0, 20, 40)]
    a, n = sl.run_stop(plan, R, np.ones_like(R, bool), "entry", 0.9)
    assert n == 0 and np.allclose(a, z.run_book(plan, R)[0], atol=1e-12)


def test_sell_next_day_and_limit_down_delays():
    R = _r(0, -0.08, -0.08, -0.05, -0.10, 0.5)
    a, n = sl.run_stop(ONE, R, np.ones_like(R, bool), "entry", 0.10)           # 第 2 天触发 → 第 3 天收盘卖,第 3 天的跌照样吃
    assert n == 1 and a[3] < -0.05 and a[4] == 0 and a[5] == 0
    R = _r(0, -0.08, -0.08, -0.10, -0.05, 0.5)                                 # 第 3 天跌停卖不掉 → 第 4 天
    a, _ = sl.run_stop(ONE, R, np.ones_like(R, bool), "entry", 0.10)
    assert a[4] < -0.05 and a[5] == 0
    on = np.ones_like(R, bool)
    on[4] = False                                                             # 第 4 天停牌 → 第 5 天
    assert sl.run_stop(ONE, R, on, "entry", 0.10)[0][5] > 0.4


def test_entry_price_kept_when_still_held_and_trailing():
    R = _r(0, -0.06, 0, -0.06, 0, 0.3)
    plan = ONE + [(2, np.array([0]), np.array([1.0]))]
    assert sl.run_stop(plan, R, np.ones_like(R, bool), "entry", 0.10)[1] == 1   # 两段各跌 6%,成本没重置才会触发
    R = _r(0, 0.3, -0.09, -0.09, 0, 0)
    assert sl.run_stop(ONE, R, np.ones_like(R, bool), "entry", 0.15)[1] == 0 and sl.run_stop(ONE, R, np.ones_like(R, bool), "trail", 0.15)[1] == 1


def test_book_stop_timing():
    r = np.array([0, -0.12, -0.04, -0.04, 0.2, 0.1, 0.1])
    x, n = sl.book_stop(r, 0.10, 60, 0.5)
    assert n == 1 and np.isclose(x[2], -0.04 - 0.5 * z.SELL) and np.isclose(x[3], -0.02) and np.isclose(x[4], 0.1)
    assert np.isclose(x[5], 0.05 - 0.5 * z.BUY) and np.isclose(x[6], 0.1)        # 第 4 天收盘回到 10% 以内 → 第 5 天收盘加回


def test_rule_needs_min_diff():
    g = {"sharpe_diff": 0.05, "p": 0.0, "max_dd_pct": -20.0, "max_dd_equal_pct": -25.0}
    assert not sl.passed({"train": g, "valid": g}, sl.SPEC["rule"]) and sl.passed({"train": {**g, "sharpe_diff": 0.2}, "valid": g}, sl.SPEC["rule"])
