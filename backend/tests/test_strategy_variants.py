"""排除 / 晚成交两个实验:排名只看股票池、没有分的照买、晚 k 天只是换成 k 天前的名单、判定。"""
import numpy as np
import pandas as pd
import pytest

from scripts import delay_cost_study as dc
from scripts import worst_exclude_study as wx
from scripts.strategy_variants import blocked_share
from services import strategy_checkup as sc


def _market(r):
    T, N = r.shape
    days = pd.bdate_range("2020-01-01", periods=T).strftime("%Y-%m-%d")
    c = pd.DataFrame(10 * np.cumprod(1 + r, axis=0), days, [f"{i:06d}" for i in range(N)])
    o = c.shift(1).fillna(10.0)                                                # 开盘 = 昨收,收益都在当天盘中
    return sc.market(o, c, pd.DataFrame(True, c.index, c.columns), pd.DataFrame(10.0, c.index, c.columns))


def test_worst_ranks_inside_pool_and_keeps_missing():
    x = np.array([[1.0, 2, 3, 4, 5, np.nan, -9]])
    pool = np.array([[True] * 6 + [False]])
    assert wx.worst(x, pool, 0.2).tolist() == [[True, False, False, False, False, False, False]]      # 池外的不占名额,没有分的不去掉


def test_late_uses_the_list_from_k_days_ago():
    r = np.random.default_rng(0).normal(0, 0.01, (60, 8))
    m, s = _market(r), np.random.default_rng(1).random((60, 8))
    a = sc.run_book(m, s, 2, 5, 0, 10, np.random.default_rng(0))["picks"]
    b = sc.run_book(m, dc.late(s, 3), 2, 5, 0, 10, np.random.default_rng(0))["picks"]
    for (t, _), (u, cs) in zip(a, b):
        assert t == u and set(cs) == set(np.argsort(-s[t - 1 - 3])[:2])
    assert np.isnan(dc.late(s, 3)[:3]).all() and (dc.late(s, 0) == s).all()


def test_delay_loses_a_one_day_signal():
    """只有次日有效的信号:正常能赚,晚一天赚不到;第 1 天的超额最大。"""
    rng = np.random.default_rng(2)
    s = rng.random((300, 20))
    r = rng.normal(0, 0.002, (300, 20))
    r[1:] += (s[:-1] - 0.5) * 0.02
    m = _market(r)
    x, y = (sc.run_book(m, k, 3, 5, 0, 5, np.random.default_rng(0)) for k in (s, dc.late(s, 1)))
    assert dc.compare(y["ret"], x["ret"])["diff_ann_pct"] < -20
    d = dc.decay(m, [x], np.ones(300, bool))
    assert d[0] > 0.5 and max(abs(v) for v in d[1:]) < 0.3


def test_decide_and_holm():
    x = lambda t, a, b: {"晚1天": {"train": {"t": t, "diff_ann_pct": a}, "valid": {"t": 0, "diff_ann_pct": b}}}  # noqa: E731
    r = {"a": x(-4, -5, -1), "b": x(-4, -5, 1), "c": x(4, 5, 1), "d": x(-2, -5, -5)}
    dc.decide(r, 0.05)
    assert [r[k]["verdict"] for k in "abcd"] == ["怕晚", "看不出", "晚了反而好", "怕晚"]
    r["e"] = x(-2, -5, -5)
    dc.decide(r, 0.05)
    assert r["d"]["verdict"] == "看不出" and dc.holm({"x": 0.01, "y": 0.04, "z": 0.03}) == pytest.approx({"x": 0.03, "z": 0.06, "y": 0.06})


def test_blocked_share():
    block = np.zeros((10, 4), bool)
    block[4, 1] = True
    assert blocked_share(np.array([f"d{i}" for i in range(10)]), "d0", [{"picks": [(5, np.array([0, 1])), (6, np.array([1, 2]))]}], block) == 25.0
