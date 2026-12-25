"""D25:状态判断只用当时的数据、确认期不倒填、HMM 过滤、择时收益和换策略的时点。"""
import numpy as np
import pandas as pd
import pytest

from scripts import regime_study as rs
from services import market_regime as mr


def _px(n=700, seed=0):
    rng = np.random.default_rng(seed)
    c = 100 * np.exp(np.cumsum(rng.normal(0, 0.012, n)))
    o = c * (1 + rng.normal(0, 0.003, n))
    return pd.DataFrame({"open": o, "high": np.maximum(o, c) * 1.004, "low": np.minimum(o, c) * 0.996, "close": c}, index=pd.bdate_range("2010-01-01", periods=n).strftime("%Y-%m-%d"))


def test_confirm_starts_on_confirmation_day():
    raw = ["oscillation"] * 3 + ["strong_trend_up"] * 7
    need = mr.persistence_min_days_for_regime("strong_trend_up")
    got = rs.confirm(raw)
    assert got == ["oscillation"] * (3 + need - 1) + ["strong_trend_up"] * (7 - need + 1)
    assert mr.apply_regime_persistence(raw, min_days_for=mr.persistence_min_days_for_regime)[3] == "strong_trend_up"   # 线上的会倒填


def test_features_match_production_and_short_window_is_enough():
    px = _px(200)
    f = rs.features(px)
    k = [{"date": i, **r} for i, r in zip(px.index, px.to_dict("records"))]
    full = mr.classify_regime(k)
    assert f.index[-1] == px.index[-1] and f["regime"].iloc[-1] == full["regime"]
    for c in rs.MORE:
        assert f[c].iloc[-1] == pytest.approx(full[c])


def test_states_and_positions_do_not_use_the_future():
    """把后面的行情改掉,前面的状态和仓位不变。"""
    a = _px(680)
    b = a.copy()
    b.iloc[640:] *= 1.5
    sa, pa = rs.signals(a, 5)
    sb, pb = rs.signals(b, 5)
    d = a.index[639]
    real = [c for c in sa if "(" not in c]
    assert sa[real].loc[:d].equals(sb[real].loc[:d]) and sa["跳跃"].notna().sum() > 80
    keep = [c for c in pa if "(" not in c]
    pd.testing.assert_frame_equal(pa[keep].loc[:d], pb[keep].loc[:d])


def test_hmm_recovers_states_and_likelihood_rises():
    rng = np.random.default_rng(1)
    s = (np.arange(900) // 90) % 2
    X = np.where(s[:, None] == 0, rng.normal(-2, 0.6, (900, 3)), rng.normal(2, 0.6, (900, 3)))
    h = rs.HMM(k=2).fit(X)
    p = h.filtered(X)
    assert max((p == s).mean(), (p != s).mean()) > 0.98
    assert all(y >= x - 1e-3 * abs(x) for x, y in zip(h.ll, h.ll[1:]))


def test_timing_measures_only_timing():
    r = np.tile([0.01, -0.01], 100)
    flat = rs.timing(np.full(200, 0.6), r)
    assert flat["gain_ann_pct"] == 0 and flat["changes_per_year"] == 0
    good = rs.timing(np.where(r > 0, 1.0, 0.0), r, cost=0)
    assert good["gain_ann_pct"] == pytest.approx(0.005 * 24400)
    assert rs.timing(np.where(r > 0, 1.0, 0.0), r)["gain_ann_pct"] < good["gain_ann_pct"]


def test_supervised_drops_unfinished_labels(monkeypatch):
    seen = []
    import sklearn.linear_model as lm

    class Fake:
        def __init__(self, **k): pass
        def fit(self, A, y): seen.append(len(y)); return self
        def predict_proba(self, A): return np.full((len(A), 2), 0.5)

    monkeypatch.setattr(lm, "LogisticRegression", Fake)
    rs.supervised(np.random.default_rng(0).random((560, 3)), np.tile([0.0, 1.0], 280), 521, "逻辑回归")
    assert seen == [501, 521]                                     # 第 t 天收盘:标签最晚到 t − 21


def test_switch_picks_best_in_same_state_and_waits():
    T = 700
    st = ["a" if (i // 25) % 2 == 0 else "b" for i in range(T)]
    R = np.zeros((T, 2))
    for i in range(1, T):
        R[i, 0 if st[i - 1] == "a" else 1] = 0.01                  # a 状态之后第 0 个赚,b 之后第 1 个赚
    x, log = rs.switch(R, st)
    assert np.isnan(x[:501]).all() and np.isfinite(x[501:]).all()
    assert [b == (0 if st[t] == "a" else 1) for t, b in zip(range(499, T - 2, 20), log)] == [True] * len(log)
    y, _ = rs.switch(R + 1e-6, [None] * T)
    assert np.isnan(y).all() or np.isfinite(y[501:]).all()


def test_decide_needs_both_segments_and_the_control():
    mk = lambda a, ta, b, tb: {"train": {"gain_ann_pct": a, "t": ta}, "valid": {"gain_ann_pct": b, "t": tb}}
    r = {"好": mk(3, 4, 3, 2), "苗头": mk(3, 4, 1, 0.5), "反": mk(-3, -4, -3, -2), "弱": mk(1, 1, 3, 3)}
    rs.decide(r)
    assert [x["verdict"] for x in r.values()] == ["收下", "有苗头", "没用", "没用"]
    r = {"好": mk(3, 4, 3, 2), "对照": mk(2, 4, 5, 3)}
    rs.decide(r, beat="对照")
    assert r["好"]["verdict"] == "没用" and r["对照"]["verdict"] == "收下"
