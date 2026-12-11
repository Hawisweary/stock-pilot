"""D29.9 ERP 研究的纯函数:前瞻收益不含当天、滚动分位只用过去、NW 回归、样本外 R² 能认出真信号。"""
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))
import erp_study as e  # noqa: E402


def test_forward_return_starts_next_day():
    close = pd.Series([1.0, 2.0, 4.0, 8.0])
    f = e.forward_log_return(close, 1)
    assert np.isclose(f.iloc[0], np.log(4 / 2))   # 信号在 0 日,从 1 日收盘到 2 日收盘
    assert f.iloc[-2:].isna().all()


def test_rolling_pct_uses_past_only():
    s = pd.Series(np.arange(300, dtype=float))
    p = e.rolling_pct(s, window=300, min_periods=250)
    assert p.iloc[-1] == 1.0 and p.iloc[:249].isna().all()


def test_nw_and_oos_detect_planted_signal():
    rng = np.random.default_rng(0)
    n, h = 3000, 20
    x = pd.Series(np.cumsum(rng.standard_normal(n)) * 0.01 + rng.standard_normal(n) * 0.001)
    y = 2.0 * x + pd.Series(rng.standard_normal(n) * 0.01)
    b, t = e.nw_t(y.values, x.values, h)
    assert abs(b - 2.0) < 0.1 and t > 5
    assert e.oos_r2(y, x, h)["oos_r2"] > 0.3
    noise = pd.Series(rng.standard_normal(n))
    assert e.oos_r2(noise, x, h)["oos_r2"] < 0.02


def test_load_shiller_lags_earnings(monkeypatch):
    raw = pd.DataFrame({"Date": ["x", 2000.01, 2000.02, 2000.03, 2000.04, 2000.1],
                        "P": [None, 100.0, 100.0, 100.0, 200.0, 200.0], "D": [None, 12.0, 12.0, 12.0, 12.0, 12.0],
                        "E": [None, 5.0, 6.0, 7.0, 8.0, 9.0], "Rate GS10": [None, 4.0, 4.0, 4.0, 4.0, 4.0]})
    monkeypatch.setattr(pd, "read_excel", lambda *a, **k: raw)
    u = e.load_shiller("x.xls", earnings_lag=3)
    assert list(u.index.strftime("%Y-%m")) == ["2000-01", "2000-02", "2000-03", "2000-04", "2000-10"]  # 2000.1 = 10 月
    assert u["erp"].iloc[:3].isna().all()
    assert np.isclose(u["erp"].iloc[3], 5.0 / 200 - 0.04)      # 4 月用 1 月的盈利
    assert np.isclose(u["tr"].iloc[1], (100 + 1) / 100)        # 月股息 = D / 12
