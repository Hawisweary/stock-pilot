import numpy as np
import pandas as pd

from services import portfolio_risk as pr


def test_var_es_methods_ordered_and_positive():
    rng = np.random.default_rng(1)
    r = rng.standard_t(4, 1000) * 0.01
    out = pr.var_es(r, 0.95, 1)
    for m in ("historical", "normal", "student_t", "cornish_fisher", "monte_carlo"):
        assert out[m]["var"] > 0 and out[m]["es"] >= out[m]["var"] - 1e-9, m
    hi = pr.var_es(r, 0.99, 1)
    assert hi["historical"]["var"] > out["historical"]["var"]
    ten = pr.var_es(r, 0.95, 10)
    assert ten["normal"]["var"] > out["normal"]["var"] * 2.5  # ≈ √10 倍
    assert "error" in pr.var_es(r[:30], 0.95)


def test_component_var_sums_to_total():
    rng = np.random.default_rng(2)
    R = rng.multivariate_normal([0, 0, 0], [[1, .5, 0], [.5, 1, 0], [0, 0, 4]], 500) * 0.01
    w = np.array([0.3, 0.3, 0.3])
    tot, comp = pr.component_var(R, w, 0.95)
    assert abs(comp.sum() - tot) < 1e-12
    assert comp[2] > comp[0]  # 高波动的那只风险贡献更大


def test_kupiec():
    ok = pr.kupiec(250, 12, 0.95)
    assert ok["ok"] and ok["expected"] == 12.5
    bad = pr.kupiec(250, 40, 0.95)
    assert not bad["ok"] and bad["p_value"] < 0.01


def test_window_return_uses_prior_close_and_marks_missing():
    idx = pd.to_datetime(["2020-01-02", "2020-01-03", "2020-01-06", "2020-01-07"])
    c = pd.DataFrame({"A": [10, 11, 9, 8], "B": [np.nan, np.nan, 5, 6]}, index=idx)
    r = pr._window_return(c, "2020-01-06", "2020-01-07")
    assert abs(r["A"] - (8 / 11 - 1)) < 1e-12
    assert np.isnan(r["B"])  # 情景前没有收盘价 → 缺(由行业代替)
