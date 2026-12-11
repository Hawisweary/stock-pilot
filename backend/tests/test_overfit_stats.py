"""D29.1 过拟合统计:纯噪音挑最优应被识破,真信号应能通过。"""
import numpy as np
import pandas as pd

from services import overfit_stats as ofs


def _noise(t=600, n=30, seed=1):
    return np.random.default_rng(seed).normal(0, 0.01, size=(t, n))


def test_pure_noise_pbo_near_half_and_dsr_not_significant():
    R = _noise()
    best = int(np.argmax([ofs.sharpe(R[:, j]) for j in range(R.shape[1])]))
    out = ofs.scan_overfit(R, best)
    assert 0.3 <= out["pbo"]["pbo"] <= 0.75
    assert out["dsr"]["dsr"] < 0.95
    assert out["warn"] is True


def test_real_signal_passes():
    rng = np.random.default_rng(2)
    t, n = 800, 12
    common = rng.normal(0, 0.01, size=(t, 1))
    drift = np.linspace(0.0, 0.0025, n)                       # 参数越大信号越强,相邻参数相近(有平台)
    R = 0.6 * common + 0.8 * rng.normal(0, 0.01, size=(t, n)) + drift
    best = n - 1
    out = ofs.scan_overfit(R, best)
    assert out["pbo"]["pbo"] < 0.2
    assert out["dsr"]["dsr"] > 0.95
    assert out["warn"] is False


def test_effective_trials():
    rng = np.random.default_rng(3)
    x = rng.normal(size=(500, 1))
    same = np.repeat(x, 10, axis=1) + 1e-9 * rng.normal(size=(500, 10))
    assert ofs.effective_trials(same) < 1.5
    assert ofs.effective_trials(rng.normal(size=(500, 10))) > 9


def test_plateau_peak_vs_smooth():
    axes = [[3, 5, 8], [45, 50, 55, 60]]
    smooth = {(a, b): 1.0 for a in axes[0] for b in axes[1]}
    smooth[(5, 50)] = 1.1
    peak = {(a, b): 0.0 for a in axes[0] for b in axes[1]}
    peak[(5, 50)] = 2.0
    assert ofs.plateau_score(smooth, axes)["score"] > 0.85
    assert ofs.plateau_score(peak, axes)["score"] < 0.1
    assert ofs.plateau_score(peak, axes)["neighbors"] == 8


def test_psr_and_short_sample_gating():
    rng = np.random.default_rng(4)
    assert ofs.psr(rng.normal(0.002, 0.01, 500)) > 0.95
    assert ofs.psr(rng.normal(-0.002, 0.01, 500)) < 0.05
    out = ofs.scan_overfit(_noise(t=50, n=12), 0)
    assert out["dsr"] is None and out["pbo"] is None
    assert any("PBO" in s for s in out["notes"])
    assert ofs.scan_overfit(_noise(t=300, n=1), 0)["notes"][0].startswith("只有 1 组")


def test_duplicate_columns_merged():
    R = _noise(t=400, n=12)
    R[:, 6:] = R[:, :6]                                         # 后 6 组和前 6 组完全一样
    out = ofs.scan_overfit(R, 8)
    assert out["trials"] == 12 and out["distinct"] == 6
    assert out["pbo"] is None and "只有 6 组" in out["notes"][0]
    D, b = ofs.distinct_columns(R, 8)
    assert D.shape[1] == 6 and b == 2


def test_returns_matrix_aligns_common_dates():
    a = [{"date": "d1", "value": 100}, {"date": "d2", "value": 110}, {"date": "d3", "value": 121}]
    b = [{"date": "d2", "value": 50}, {"date": "d3", "value": 25}]
    R, dates = ofs.returns_matrix([a, b])
    assert dates == ["d3"]
    assert np.allclose(R, [[0.1, -0.5]])


def test_parameter_scan_attaches_overfit(monkeypatch):
    from services import backtest_engine as be

    dates = [str(d.date()) for d in pd.bdate_range("2024-01-01", periods=260)]
    rng = np.random.default_rng(5)

    def fake_run(days, top_n, min_score, strategy, end_date=None, **kw):
        r = rng.normal(0, 0.01, len(dates))
        v = 1e5 * np.cumprod(1 + r)
        sr = float(r.mean() / r.std() * np.sqrt(252))
        return {"total_return_pct": round((v[-1] / 1e5 - 1) * 100, 2), "sharpe": round(sr, 2), "max_drawdown_pct": -5.0,
                "daily_values": [{"date": d, "value": float(x)} for d, x in zip(dates, v)]}

    monkeypatch.setattr(be, "run_backtest", fake_run)
    out = be.run_parameter_scan(days=260)
    of = out["overfit"]
    assert of["trials"] == 12 and of["days"] == 259
    assert of["pbo"] is not None and of["dsr"] is not None and of["plateau"] is not None
    assert of["dsr"]["best_sharpe_annual"] is not None


def test_nearest_score_snap_no_future_fallback():
    """没有不晚于当天的分数时返回 None,不能拿之后的分数补(前视)。"""
    from services.strategy_selector import nearest_dividend_yield, nearest_score_snap

    snap = {"000001": {"2026-05-21": 70.0, "2026-06-01": 60.0}}
    assert nearest_score_snap(snap, "000001", "2026-01-05") is None
    assert nearest_score_snap(snap, "000001", "2026-05-25") == 70.0
    assert nearest_score_snap(snap, "000001", "2026-06-02") == 60.0
    assert nearest_dividend_yield({"000001": {"2026-05-21": 0.03}}, "000001", "2026-01-05") is None
