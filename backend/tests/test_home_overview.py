"""概览页接口:组合平均走势、下次调仓;指标口径用全部流水。"""
from datetime import date

import pytest

from services import home_overview as ho


def test_average_curve_new_portfolio_does_not_pull_line_to_zero():
    snaps = [(1, "2026-01-05", 100.0), (1, "2026-01-06", 110.0), (1, "2026-01-07", 121.0),
             (2, "2026-01-06", 200.0), (2, "2026-01-07", 200.0)]
    c = ho.average_curve(snaps)
    assert [p["ret_pct"] for p in c] == [0.0, 10.0, 15.5]  # 1.10 × (1 + (10% + 0%) / 2)
    assert ho.average_curve([]) == []


def test_average_curve_starts_when_half_exist():
    """最早的组合独自涨了 50%,不算进"全体"的线"""
    snaps = [(1, "2026-01-05", 100.0), (1, "2026-01-06", 150.0)]
    snaps += [(p, "2026-01-07", 100.0) for p in (2, 3, 4)] + [(1, "2026-01-07", 150.0)]
    snaps += [(p, "2026-01-08", 110.0) for p in (2, 3, 4)] + [(1, "2026-01-08", 165.0)]
    assert [(p["date"], p["ret_pct"]) for p in ho.average_curve(snaps)] == [("2026-01-07", 0.0), ("2026-01-08", 10.0)]


def test_average_curve_skips_days_when_few_reported():
    """只有 1 个组合记了净值的日子不画;它的涨跌到下一个完整的日子只算一次"""
    d1, d2, d3 = "2026-01-05", "2026-01-06", "2026-01-07"
    snaps = [(p, d1, 100.0) for p in (1, 2, 3, 4)] + [(1, d2, 120.0)]
    snaps += [(1, d3, 120.0)] + [(p, d3, 100.0) for p in (2, 3, 4)]
    assert [(p["date"], p["ret_pct"]) for p in ho.average_curve(snaps)] == [(d1, 0.0), (d3, 5.0)]
    # 个别没记的按没动算
    assert ho.average_curve([(1, d1, 100.0), (2, d1, 100.0), (2, d2, 110.0)])[-1]["ret_pct"] == 5.0


@pytest.mark.parametrize("last,today,left,day", [
    ("2026-12-10", date(2026, 12, 16), 1, "2026-12-17"),   # 周四 + 5 个交易日 = 下周四
    ("2026-12-10", date(2026, 12, 17), 0, "2026-12-17"),
    ("2026-11-01", date(2026, 12, 19), 0, "2026-12-21"),   # 早过期了,今天周六 → 下周一
])
def test_next_rebalance_weekly(last, today, left, day):
    assert ho.next_rebalance("weekly", last, today) == {"days_left": left, "date": day}


def test_next_rebalance_off():
    assert ho.next_rebalance("none", "2026-12-10", date(2026, 12, 16)) is None


def test_days_behind():
    assert ho._trading_days_behind("2026-12-15", date(2026, 12, 16)) == 0   # 今天的要收盘后才有
    assert ho._trading_days_behind("2026-12-14", date(2026, 12, 16)) == 1
    assert ho._trading_days_behind("2026-12-11", date(2026, 12, 14)) == 0   # 隔周末
    assert ho._trading_days_behind(None, date(2026, 12, 16)) is None
