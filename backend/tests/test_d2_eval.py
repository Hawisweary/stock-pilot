"""D2 V5 去留检验:三条标准的计算和裁决(合成数据)。"""
import numpy as np
import pandas as pd

from services import d2_eval as de


def _panel(n_days=300, n_codes=120, seed=0):
    rng = np.random.default_rng(seed)
    dates = [d.strftime("%Y-%m-%d") for d in pd.bdate_range("2024-01-01", periods=n_days)]
    codes = [f"{600000 + i}" for i in range(n_codes)]
    rets = rng.normal(0, 0.02, (n_days, n_codes))
    close = pd.DataFrame(100 * np.exp(np.cumsum(rets, axis=0)), index=dates, columns=codes)
    return close, dates, codes, rng


def test_nw_t_and_forward_returns():
    assert np.isnan(de.nw_t([0.1] * 5, 3))
    x = np.r_[np.full(50, 0.05), np.full(50, 0.07)]
    assert de.nw_t(x + np.random.default_rng(1).normal(0, 0.01, 100), 4) > 10
    close = pd.DataFrame({"A": [10, 11, 12, 13, 14.0]}, index=list("abcde"))
    f = de.forward_returns(close, h=2, lag=1)
    assert f.loc["a", "A"] == 13 / 11 - 1 and np.isnan(f.loc["c", "A"])


def test_predictive_signal_passes_c1_and_c2_and_baseline_clone_fails_c2():
    close, dates, codes, rng = _panel()
    fwd = de.forward_returns(close, 20, 1)
    good = fwd + rng.normal(0, fwd.std().mean() * 1.5, fwd.shape)          # 和未来收益有关
    size = pd.DataFrame(rng.normal(0, 1, close.shape), index=dates, columns=codes)
    base = {"size": size, "rev21": -(close / close.shift(21) - 1)}
    sd = dates[30:260]
    r = de.evaluate(good.loc[sd], close, {k: v.loc[sd] for k, v in base.items()}, {}, h=20, lag=1, top_n=10)
    assert r["c1"]["pass"] and r["c1"]["mean_rank_ic"] > 0.1
    assert r["c2"]["pass"]
    clone = size.loc[sd] + rng.normal(0, 0.01, size.loc[sd].shape)          # 就是基线因子本身
    r2 = de.evaluate(clone, close, {k: v.loc[sd] for k, v in base.items()}, {}, h=20, lag=1, top_n=10)
    assert not r2["c2"]["pass"] and abs(r2["c2"]["mean_resid_rank_ic"] or 0) < 0.05


def test_topn_excess_costs_and_year_rule():
    close, dates, codes, rng = _panel(n_days=600)
    fwd = de.forward_returns(close, 20, 1)
    sig = fwd.copy()                                                       # 完美预见
    pe = de.topn_excess(sig.iloc[:560], fwd.iloc[:560], h=20, top_n=10, round_trip_bps=30)
    assert (pe["excess"] > 0).all() and pe["turnover"].iloc[0] == 1.0
    no_cost = de.topn_excess(sig.iloc[:560], fwd.iloc[:560], h=20, top_n=10, round_trip_bps=0)
    assert (no_cost["port"] - pe["port"]).iloc[1:].round(6).isin([round(t * 30 / 1e4, 6) for t in pe["turnover"].iloc[1:]]).all()
    r = de.evaluate(sig.iloc[:560], close, {}, {}, h=20, lag=1, top_n=10)
    assert len(r["c3"]["full_years"]) == 2 and r["c3"]["pass"] is True


def test_short_sample_marks_c3_insufficient_and_verdicts():
    close, dates, codes, rng = _panel(n_days=200)
    fwd = de.forward_returns(close, 20, 1)
    r = de.evaluate(fwd.iloc[:150], close, {}, {}, h=20, lag=1, top_n=10)
    assert r["c3"]["pass"] is None and "完整年份" in r["c3"]["note"]
    mk = lambda a, b, c: {"c1": {"pass": a}, "c2": {"pass": b}, "c3": {"pass": c}}
    assert de.verdict(mk(False, True, True)).startswith("①不过")
    assert de.verdict(mk(True, False, True)).startswith("过①不过②")
    assert de.verdict(mk(True, True, None)).startswith("①②通过")
    assert de.verdict(mk(True, True, True)).startswith("三条都过")


def test_baseline_factors_shapes_and_loss_dummy():
    close, dates, codes, rng = _panel()
    mv = pd.DataFrame(rng.uniform(1e5, 1e7, close.shape), index=dates, columns=codes)
    pe = pd.DataFrame(rng.normal(20, 30, close.shape), index=dates, columns=codes)
    turn = pd.DataFrame(rng.uniform(0.5, 5, close.shape), index=dates, columns=codes)
    ind = {c: ("银行" if i % 2 else "电子") for i, c in enumerate(codes)}
    base, extra = de.baseline_factors(close, {"total_mv": mv, "turnover_rate": turn, "pe_ttm": pe}, ind, dates[260:])
    assert set(base) == set(de.BASELINES)
    d = dates[270]
    assert base["mom12_1"].loc[d].notna().all() and base["ep_ind"].loc[d].between(0, 1).all()
    assert ((extra["loss"].loc[d] == 1) == (pe.loc[d] <= 0)).all()
    assert (base["ep_ind"].loc[d][pe.loc[d] <= 0] == 0).all()
