"""D30 跨资产研究脚本的纯函数:对齐、信号、三种检验、BH、通过判定。"""
import math
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))
import xasset_linkage_study as xs  # noqa: E402


def test_bh_qvalues_known():
    q = xs.bh_qvalues([0.01, 0.04, 0.03, 0.2, float("nan")])
    assert [round(v, 3) for v in q[:4]] == [0.04, 0.053, 0.053, 0.2]
    assert math.isnan(q[4])


def test_align_uses_latest_known_value():
    s = pd.Series([1.0, 2.0], index=pd.to_datetime(["2024-01-05", "2024-01-08"]))
    days = pd.to_datetime(["2024-01-04", "2024-01-05", "2024-01-06", "2024-01-09"])
    a = xs.align(s, days)
    assert math.isnan(a.iloc[0]) and list(a.iloc[1:]) == [1.0, 1.0, 2.0]


def test_gpr_signal_ignores_zero():
    x = pd.Series([0.0] + [100.0] * 40, index=pd.bdate_range("2024-01-01", periods=41))
    d1, s20 = xs.signals(x, "gpr")
    assert np.isfinite(d1.dropna()).all() and len(d1.dropna()) > 0


def _synthetic(lead=0.0, d20=0.0, n=900, seed=0):
    rng = np.random.default_rng(seed)
    days = pd.bdate_range("2018-01-01", periods=n)
    xr = rng.normal(0, 0.01, n)
    x = pd.Series(100 * np.exp(np.cumsum(xr)), index=days)
    bench = pd.Series(rng.normal(0, 0.01, n), index=days)
    eoc = rng.normal(0, 0.01, n)
    eoc[1:] += lead * xr[:-1]                       # 外部 t 日变化 → 组 t+1 开盘后超额
    goc = pd.Series(eoc, index=days) + bench
    gr = goc.copy()
    return x, gr, goc, bench, bench


def test_pair_stats_detects_next_day_lead():
    x, gr, goc, br, boc = _synthetic(lead=0.5)
    st = xs.pair_stats(x, "ret", gr, goc, br, boc)
    assert st["next_open_t"] > 5 and st["days"] > 800
    null = xs.pair_stats(*_synthetic(lead=0.0, seed=1)[:1], "ret", *_synthetic(lead=0.0, seed=1)[1:])
    assert abs(null["next_open_t"]) < 3


def test_pair_stats_window_split():
    x, gr, goc, br, boc = _synthetic(lead=0.5)
    split = pd.Timestamp("2019-12-31")
    a = xs.pair_stats(x, "ret", gr, goc, br, boc, hi=split)
    b = xs.pair_stats(x, "ret", gr, goc, br, boc, lo=split + pd.Timedelta(days=1))
    assert a["days"] + b["days"] <= xs.pair_stats(x, "ret", gr, goc, br, boc)["days"] + 1
    assert a["start"] < "2018-04-01" and b["start"] >= "2020-01-01"


def test_verdict_requires_validation_same_sign():
    rows = [
        {"discovery": {"days": 1000, "next_open_t": 5.0, "d20_nw_t": 0.1}, "validation": {"next_open_t": 2.5, "d20_nw_t": 0.0}},
        {"discovery": {"days": 1000, "next_open_t": 5.0, "d20_nw_t": 0.1}, "validation": {"next_open_t": -2.5, "d20_nw_t": 0.0}},
        {"discovery": {"days": 100, "next_open_t": 9.0}, "validation": {"next_open_t": 9.0}},
    ]
    xs.verdict(rows, 0.10)
    assert rows[0]["passes"] == ["next_open"]
    assert rows[1]["passes"] == []
    assert rows[2]["passes"] == [] and rows[2]["next_open_q"] is None


def test_nw_t_matches_iid_without_autocorrelation():
    rng = np.random.default_rng(3)
    x = rng.normal(size=5000)
    y = 0.05 * x + rng.normal(size=5000)
    t_nw = xs.nw_t(x, y, 5)
    t_iid = np.corrcoef(x, y)[0, 1] * math.sqrt(5000)
    assert abs(t_nw - t_iid) < 0.6
