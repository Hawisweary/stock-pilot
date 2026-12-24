"""D14 仓位实验:分钱的算法、净值推进、判定规则。"""
import numpy as np

from scripts import sizing_study as z


def _cov(seed=0, n=15):
    a = np.random.default_rng(seed).normal(size=(60, n)) * np.linspace(0.01, 0.05, n)
    return a.T @ a / 60


def test_erc_equal_contributions():
    V = _cov()
    w = z.erc(V)
    rc = w * (V @ w)
    assert abs(w.sum() - 1) < 1e-12 and np.allclose(rc / rc.sum(), 1 / 15, atol=1e-6)


def test_caps_and_min_var():
    V, top = _cov(), 2 / 15
    for k in ("inv_vol", "erc", "min_var"):
        w = z.weights({"w": k, "cap": 2}, V)
        assert abs(w.sum() - 1) < 1e-9 and w.min() >= 0 and w.max() <= top + 1e-9
    var = lambda w: w @ V @ w  # noqa: E731
    mv = var(z.weights({"w": "min_var", "cap": 2}, V))
    assert mv <= var(z.weights({"w": "erc", "cap": 2}, V)) + 1e-12 and mv < var(np.full(15, 1 / 15))


def test_target_vol_scales_down_only():
    V = np.eye(4) * (0.4 ** 2 / 244) * 4                                      # 等权组合年化正好 40%
    assert np.isclose(z.weights({"w": "equal", "target_vol": 0.2}, V).sum(), 0.5)
    assert np.isclose(z.weights({"w": "equal", "target_vol": 0.8}, V).sum(), 1.0)


def test_run_book_timing_and_cost():
    R = np.zeros((6, 2))
    R[1, 0], R[2, 0], R[4, 1] = 0.5, 0.1, 0.2                                   # 第 1 天成交:当天的涨幅不算
    out, _ = z.run_book([(1, np.array([0]), np.array([1.0])), (3, np.array([1]), np.array([0.5]))], R)
    assert np.isclose(out[1], -z.BUY) and np.isclose(out[2], 0.1 * (1 / (1 - z.BUY)), atol=1e-3)
    assert np.isclose(out[3], -(z.SELL + 0.5 * z.BUY), atol=1e-5) and np.isclose(out[4], 0.1, atol=1e-3)
    assert out[0] == 0 and out[5] == 0


def test_compare_and_rule():
    rng = np.random.default_rng(1)
    b = rng.normal(0.0003, 0.015, (1500, 3))
    r = z.compare(b + 0.0008, b, n=300)
    assert r["p"] == 0 and r["sharpe_diff"] > 0.5
    good = {"sharpe_diff": 0.2, "p": 0.001, "max_dd_pct": -20.0, "max_dd_equal_pct": -25.0}
    assert z.passed({"train": good, "valid": {**good, "p": 0.4}}, 0.0125)
    assert not z.passed({"train": {**good, "p": 0.02}, "valid": good}, 0.0125)
    assert not z.passed({"train": good, "valid": {**good, "max_dd_pct": -26.0}}, 0.0125)
