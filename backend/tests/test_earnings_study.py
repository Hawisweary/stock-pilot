"""D14 财报实验:财报日怎么对到交易日、躲开的时间、反应差次日卖、和普通净值一致。"""
import numpy as np
import pandas as pd

from scripts import earnings_study as e
from scripts import sizing_study as z

ONE = [(0, np.array([0]), np.array([1.0]))]


def test_load_events_first_announcement(tmp_path):
    for t, col, rows in (("income", "f_ann_date", [("000001.SZ", "20240331", "20240420"), ("000001.SZ", "20240331", "20240830"), ("000002.SZ", "20201231", "20240105")]),
                         ("fina_indicator", "ann_date", [("000001.SZ", "20240331", "20240419"), ("000001.SZ", "20231231", "20240419")])):
        (tmp_path / t).mkdir()
        pd.DataFrame(rows, columns=["ts_code", "end_date", col]).to_parquet(tmp_path / t / "a.parquet")
    d = e.load_events(str(tmp_path))
    assert d.to_dict("records") == [{"code": "000001", "ann": pd.Timestamp("2024-04-19")}]     # 取最早;同一天的年报和一季报算一次;旧报告不算


def test_event_day_and_spread():
    days = pd.to_datetime(["2024-04-18", "2024-04-19", "2024-04-22", "2024-04-23"])
    ev = e.event_days(pd.DataFrame({"code": ["000001", "000002"], "ann": pd.to_datetime(["2024-04-20", "2024-04-19"])}), days, ["000001", "000002"])
    assert ev[:, 0].tolist() == [False, False, True, False] and ev[:, 1].tolist() == [False, True, False, False]
    assert e.spread(ev, -1, 0)[:, 0].tolist() == [False, True, True, False] and e.spread(ev, 1, 1)[:, 0].tolist() == [False, False, False, True]


def test_no_events_equals_plain_book():
    rng = np.random.default_rng(0)
    R = rng.normal(0, 0.01, (60, 6))
    plan = [(t, rng.choice(6, 3, False), np.full(3, 1 / 3)) for t in (0, 20, 40)]
    on = np.ones_like(R, bool)
    base = z.run_book(plan, R)[0]
    for kw in ({}, {"out_mask": ~on}, {"bad": ~on}):
        a, n = e.run_events(plan, R, on, **kw)
        assert n == 0 and np.allclose(a, base, atol=1e-12)


def test_avoid_window_misses_only_event_days():
    R = np.array([0, 0.02, 0.03, -0.2, -0.05, 0.04]).reshape(-1, 1)             # 第 3 天是财报日
    ev = np.zeros_like(R, bool)
    ev[3] = True
    a, n = e.run_events(ONE, R, np.ones_like(ev), out_mask=e.spread(ev, -1, 0))
    assert n == 1 and np.isclose(a[2], 1.03 * (1 - z.SELL) - 1, atol=1e-4) and a[3] == 0 and np.isclose(a[4], -z.BUY, atol=1e-4) and np.isclose(a[5], 0.04, atol=1e-4)


def test_bad_reaction_sells_next_close():
    R = np.zeros((7, 3))
    R[2, 0], R[3, 0], R[4, 0], R[5, 0] = -0.06, -0.04, 0.02, 0.5                 # 财报日第 2 天;第 3 天收盘看到,第 4 天收盘卖
    ev = np.zeros_like(R, bool)
    ev[2, 0] = True
    bad = e.reaction(R, ev, -0.05)
    assert bad[3, 0] and bad.sum() == 1
    a, n = e.run_events(ONE, R, np.ones_like(ev), bad=bad)
    assert n == 1 and np.isclose(a[4], 1.02 * (1 - z.SELL) - 1, atol=1e-4) and a[5] == 0
