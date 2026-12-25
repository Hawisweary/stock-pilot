"""美股价量因子(D1 第一批):算法和手算一致、不看未来、历史成分、退市处理。"""
import numpy as np
import pandas as pd
import pytest

from services import us_factors as uf


@pytest.fixture(scope="module")
def panel():
    rng, days = np.random.default_rng(3), pd.bdate_range("2015-01-01", periods=420)
    codes = [f"S{i}" for i in range(8)]
    r = pd.DataFrame(rng.normal(0.0005, 0.02, (420, 8)), days, codes)
    close = 50 * (1 + r).cumprod()
    close.loc[days[300]:, "S7"] = np.nan                                   # 退市
    amt = pd.DataFrame(rng.uniform(1e7, 1e9, (420, 8)), days, codes).where(close.notna())
    return uf.Panel(close, amt, pd.DataFrame(True, days, codes))


def test_against_hand_calc(panel):
    f, c, d, i = uf.compute(panel), panel.close, panel.close.index[400], 400
    r = c.pct_change(fill_method=None)
    m = r.mean(axis=1)
    x = c["S1"]
    assert f["US01"].loc[d, "S1"] == pytest.approx(x.iloc[i] / x.iloc[i - 5] - 1)
    assert f["US03"].loc[d, "S1"] == pytest.approx(x.iloc[i - 21] / x.iloc[i - 252] - 1)
    assert f["US05"].loc[d, "S1"] == pytest.approx(x.iloc[i] / x.iloc[i - 251:i + 1].max())
    a, b = r["S1"].iloc[i - 251:i + 1], m.iloc[i - 251:i + 1]
    assert f["US08"].loc[d, "S1"] == pytest.approx(np.polyfit(b, a, 1)[0])
    a, b = r["S1"].iloc[i - 59:i + 1], m.iloc[i - 59:i + 1]
    assert f["US10"].loc[d, "S1"] == pytest.approx((a - np.polyval(np.polyfit(b, a, 1), b)).std(ddof=0))
    assert f["US13"].loc[d, "S1"] == pytest.approx(x.iloc[i - 231] / x.iloc[i - 252] - 1)
    assert set(f) == set(uf.FACTORS)


def test_no_lookahead(panel):
    d = panel.close.index[390]
    a, b = uf.compute(panel), uf.compute(panel.until(d))
    for k in uf.FACTORS:
        pd.testing.assert_series_equal(a[k].loc[d], b[k].loc[d], check_names=False)


def test_forward_return_and_delisting(panel):
    f, c = uf.forward_returns(panel, 20), panel.close
    assert f.iloc[100, 0] == pytest.approx(c.iloc[121, 0] / c.iloc[101, 0] - 1)
    assert f.iloc[290, 7] == pytest.approx(c.iloc[299, 7] / c.iloc[291, 7] - 1)      # 持有中退市:按最后收盘价
    assert np.isnan(f.iloc[299, 7]) and np.isnan(f.iloc[310, 7])                     # 退市后买不到
    assert f.iloc[-21:].isna().all().all()


def test_members_are_point_in_time():
    days = pd.bdate_range("2020-01-01", periods=10)
    u = pd.DataFrame({"instrument": ["A", "A", "B"], "start": ["2019-01-01", "2020-01-10", "2020-01-06"], "end": ["2020-01-03", "", ""]})
    m = uf.member_mask(u, days, ["A", "B", "C"])
    assert m["A"].tolist() == [True] * 3 + [False] * 4 + [True] * 3
    assert m["B"].tolist() == [False] * 3 + [True] * 7 and not m["C"].any()


def test_pool_needs_a_year(panel):
    p = uf.pool(panel)
    assert not p.iloc[uf.MIN_HISTORY - 2].any() and p.iloc[uf.MIN_HISTORY - 1].all() and not p.iloc[305]["S7"]


def test_study_runs_on_random_data():
    """纯随机行情:没有因子该被收下,也没有用到未来数据。"""
    from scripts import us_factor_admission as s

    rng, days = np.random.default_rng(5), pd.bdate_range("2015-01-01", "2025-06-30")
    codes = [f"S{i:03d}" for i in range(320)]
    close = pd.DataFrame(100 * np.exp(np.cumsum(rng.normal(0, 0.02, (len(days), 320)), axis=0)), days, codes)
    amt = pd.DataFrame(rng.uniform(1e7, 1e9, close.shape), days, codes)
    out = s.study(uf.Panel(close, amt, pd.DataFrame(True, days, codes)))
    assert not out["lookahead"] and out["periods"]["valid"][1] <= "2025-05-31"
    assert sum(r["verdict"] == "收下" for r in out["results"].values()) <= 1
