"""预告最差的不买:只和当天及以前的预告比、60 天到期、新预告重判、随机对照、全买模式、判定。"""
import numpy as np
import pandas as pd
import pytest

from scripts import forecast_exclude_study as fx
from scripts.strategy_variants import compare
from services import strategy_checkup as sc

F = {"worst": 0.2, "keep_days": 6, "window_days": 50, "min_events": 5}


def _events(n=40, seed=0):
    rng = np.random.default_rng(seed)
    return pd.DataFrame({"ts_code": [f"{i % 10:06d}" for i in range(n)], "t0": np.sort(rng.integers(0, 80, n)), "x": rng.normal(size=n)})


POS = {f"{i:06d}": i for i in range(10)}


def test_flags_never_use_later_forecasts():
    e = _events()
    full, d = fx.flags(e, "x", (100, 10), POS, F)
    assert d["bad"].any() and not d["bad"].iloc[:4].any()                       # 不够 5 份之前不判
    for cut in (30, 55):
        part, _ = fx.flags(e[e["t0"] <= cut], "x", (100, 10), POS, F)
        assert (part[:cut + 1] == full[:cut + 1]).all()


def test_block_expires_and_new_forecast_rejudges():
    b = fx.spread(np.array([10, 13]), np.array([0, 0]), np.array([True, False]), (40, 2), 20)
    assert not b[9, 0] and b[10:13, 0].all() and not b[13:, 0].any() and not b[:, 1].any()
    assert fx.spread(np.array([10]), np.array([0]), np.array([True]), (40, 2), 20)[:, 0].sum() == 20


def _market(T=120, N=10, seed=1):
    days = pd.bdate_range("2020-01-01", periods=T).strftime("%Y-%m-%d")
    r = np.random.default_rng(seed).normal(0, 0.01, (T, N))
    r[:, 0] -= 0.01                                                            # 第 0 只一直跌
    c = pd.DataFrame(10 * np.cumprod(1 + r, axis=0), days, list(POS)[:N])
    o = c.shift(1).fillna(10.0)
    return sc.market(o, c, pd.DataFrame(True, c.index, c.columns), pd.DataFrame(10.0, c.index, c.columns))


def test_buy_everyone_matches_equal_weight_and_blocking_loser_helps():
    m = _market()
    s = np.zeros(m.close.shape)
    a = sc.run_book(m, s, None, 20, 0, 1, np.random.default_rng(0))
    assert all(len(p) == 10 for _, p in a["picks"])
    assert a["ret"][1] == pytest.approx((m.close[1] / m.open[1]).mean() * (1 - 0) - 1 - sc.BUY, abs=2e-5)
    block = np.zeros(s.shape, bool)
    block[:, 0] = True
    b = sc.run_book(m, np.where(block, np.nan, s), None, 20, 0, 1, np.random.default_rng(0))
    assert all(0 not in p and len(p) == 9 for _, p in b["picks"])
    assert compare(b["ret"], a["ret"])["diff_ann_pct"] == pytest.approx(24, abs=8)      # 每天 −1% 的那只占十分之一


def test_random_control_finds_real_loser_only():
    m, seg = _market(T=200), {"all": np.ones(200, bool)}
    e = pd.DataFrame({"ts_code": list(POS) * 3, "t0": np.repeat([5, 65, 125], 10)})
    e["bad"] = e["ts_code"] == "000000"
    good = fx.random_pool_gain(m, e, m.close.shape, POS, 1, seg, draws=200)["all"]
    e["bad"] = e["ts_code"] == "000005"
    none = fx.random_pool_gain(m, e, m.close.shape, POS, 1, seg, draws=200)["all"]
    assert good["gross_ann_pct"] > 10 and good["p_random"] < 0.05 and none["p_random"] > 0.1


def test_judge():
    x = lambda t1, d1, t2, d2: {"train": {"t": t1, "diff_ann_pct": d1}, "valid": {"t": t2, "diff_ann_pct": d2}}  # noqa: E731
    r = {"a": {"策略平均": x(3, 1, 2, 1), "股票池": x(0, 0, 0, 0)}, "b": {"策略平均": x(3, 1, 1.5, 1), "股票池": x(3, 1, 2, 1)}}
    fx.judge(r, fx.SPEC["rule"])
    assert r["a"]["verdict"] == "收下" and r["b"]["verdict"] == "只在大范围分散时有用"
    r = {"a": {"策略平均": x(-3, -1, 2, 1), "股票池": x(3, 1, 1, 1)}}
    fx.judge(r, fx.SPEC["rule"])
    assert r["a"]["verdict"] == "没过"
