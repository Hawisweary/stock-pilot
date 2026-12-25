"""策略体检的撮合:用手算得出来的小行情核对。"""
import numpy as np
import pandas as pd
import pytest

from services import strategy_checkup as sc


def mk(open_, close, limit=10.0):
    d = list(pd.date_range("2020-01-01", periods=len(open_)).strftime("%Y-%m-%d"))
    c = [f"{i:06d}" for i in range(len(open_[0]))]
    o, cl = pd.DataFrame(open_, d, c, dtype=float), pd.DataFrame(close, d, c, dtype=float)
    return sc.market(o, cl, pd.DataFrame(True, d, c), pd.DataFrame(limit, d, c))


RNG = np.random.default_rng(0)


def test_buy_next_open_and_costs():
    m = mk([[10, 10], [10, 10], [11, 10], [11, 10]], [[10, 10], [10.5, 10], [11, 10], [11, 10]])
    s = np.array([[1, 0.5]] * 4)
    b = sc.run_book(m, s, 1, 10, 0, 1, RNG)
    assert b["ret"][1] == pytest.approx((1 - sc.BUY) * 1.0 + 0.05 - 1, abs=1e-3)      # 第 2 天开盘 10 买,收 10.5
    assert np.isnan(b["ret"][0]) and list(b["picks"][0][1]) == [0]


def test_signal_day_close_never_earned():
    m = mk([[10], [12], [12]], [[12], [12], [12]], limit=30)                         # 信号日当天涨的 20% 拿不到
    assert np.nansum(sc.run_book(m, np.ones((3, 1)), 1, 5, 0, 1, RNG)["ret"]) == pytest.approx(-sc.BUY, abs=1e-9)


def test_limit_up_skipped_limit_down_stuck():
    m = mk([[10, 10], [11, 10], [11, 10], [9.9, 10], [9.9, 10]], [[10, 10], [11, 10], [11, 10], [9.9, 10], [9.9, 10]])
    assert list(sc.run_book(m, np.array([[2, 1]] * 5), 1, 9, 0, 1, RNG)["picks"][0][1]) == [1]      # 开盘涨停换下一只
    s = np.array([[2, 1], [2, 1], [1, 2], [1, 2], [1, 2]])
    b = sc.run_book(m, s, 1, 1, 0, 2, RNG)
    assert list(b["picks"][0][1]) == [0] and len(b["picks"][1][1]) == 0 and list(b["picks"][2][1]) == [1]   # 开盘跌停卖不掉


def test_suspended_keeps_last_price():
    m = mk([[10], [10], [np.nan], [8]], [[10], [10], [np.nan], [8]], limit=30)
    b = sc.run_book(m, np.ones((4, 1)), 1, 9, 0, 1, RNG)
    assert b["ret"][2] == 0 and b["ret"][3] == pytest.approx(-0.2, abs=2e-3)


def test_turtle_stop():
    p = [[10], [10], [10], [7.5], [7.5], [7.5]]
    m = mk(p, p, limit=40)
    b = sc.run_turtle(m, np.array([[100], [100], [np.nan], [np.nan], [np.nan], [np.nan]]), np.ones((6, 1)), 1, 1, RNG)
    assert b["ret"][3] == pytest.approx(-0.25, abs=1e-3)
    assert b["ret"][4] == pytest.approx(-sc.SELL, abs=1e-6) and b["ret"][5] == 0                    # 收盘跌破 8,次日开盘卖


def test_random_and_pool_agree():
    rng = np.random.default_rng(3)
    p = 10 * np.cumprod(1 + rng.normal(0, 0.01, (60, 80)), axis=0)
    m = mk(p, p)
    r = sc.random_excess(m, [1, 21], 10, 20, 500, rng)
    assert abs(r.mean()) < 0.005 and sc.beat_random(1.0, r[0]) == pytest.approx(1 / 501)
    assert np.isfinite(sc.pool_return(m, 1)[1:59]).all()
    best = np.argsort(-(p[21] / p[1]))[:10]
    assert sc.period_excess(m, [(1, best)], 20)[0] > r[0].max() - 1e-9


def test_snapshot():
    from api.research_findings import strategy_checkup
    d = strategy_checkup()
    assert len(d["strategies"]) == 8 and d["periods"]["valid"][1] <= "2025-06-30" and d["months"][-1] <= "2025-06"
    for x in d["strategies"]:
        assert len(x["nav"]) == len(d["months"]) == len(d["pool"])
        assert x["pass"] == (x["beats_random"] and min(x[g]["net_excess_ann_pct"] for g in ("train", "valid")) > 0)
