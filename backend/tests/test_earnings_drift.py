"""业绩公布后漂移:超预期算对、只用公布当天能看到的数、反应和可用日不偷看。"""
import numpy as np
import pandas as pd
import pytest

from scripts import earnings_drift_study as ed

Q = pd.date_range("2018-03-31", periods=20, freq="QE")


def _v(code="000001", seed=0, lag=30):
    q = np.random.default_rng(seed).uniform(5, 10, 20)
    cum = pd.Series(q).groupby(Q.year).cumsum().to_numpy()
    return pd.DataFrame({"ts_code": code, "end_date": Q, "known_date": Q + pd.Timedelta(days=lag), "n_income_attr_p": cum, "revenue": cum * 10}), q


def test_sue_matches_hand_calc():
    v, q = _v()
    e = ed.events(v).set_index("end_date")
    d = q[4:] - q[:-4]                                                         # d[i] = 第 i+4 季的同比变化
    for i in (12, 15, 19):                                                     # 一季报 / 年报 / 年报
        assert e.loc[Q[i], "sue_np"] == pytest.approx(d[i - 4] / np.std(d[max(0, i - 12):i - 4], ddof=1))
    assert e.loc[Q[19], "sue_rev"] == pytest.approx(e.loc[Q[19], "sue_np"])
    assert np.isnan(e.loc[Q[9], "sue_np"]) and np.isfinite(e.loc[Q[10], "sue_np"])   # 满 6 个历史同比才算


def test_later_corrections_and_future_reports_do_not_change_past_events():
    v, _ = _v()
    fix = v.iloc[[8, 12]].copy()
    fix["n_income_attr_p"], fix["known_date"] = 99.0, pd.Timestamp("2022-08-01")
    a = ed.events(v).set_index("end_date")["sue_np"]
    b = ed.events(pd.concat([v, fix])).set_index("end_date")["sue_np"]
    old = Q[(Q + pd.Timedelta(days=30)) < "2022-08-01"]
    pd.testing.assert_series_equal(a.loc[old], b.loc[old])
    assert a.loc[Q[18]] != pytest.approx(b.loc[Q[18]]) and len(a) == len(b)       # 更正之后的事件才用新数;更正本身不算一次公布
    c = ed.events(v[v["known_date"] <= "2021-12-31"]).set_index("end_date")["sue_np"]
    pd.testing.assert_series_equal(a.loc[c.index], c)


def test_two_reports_same_day_keep_the_newer():
    v, _ = _v()
    v.loc[v["end_date"] == Q[7], "known_date"] = Q[8] + pd.Timedelta(days=30)      # 年报和一季报同一天
    e = ed.events(v)
    assert not e["known_date"].duplicated().any() and Q[7] not in set(e["end_date"]) and Q[8] in set(e["end_date"])


def test_reaction_and_availability():
    days = pd.bdate_range("2022-04-20", periods=40).strftime("%Y-%m-%d")
    close = pd.DataFrame(10.0, index=days, columns=["000001", "000002", "600000"])
    open_ = close.copy()
    t = 8                                                                      # 公告日是周六 → 公布日是下周一
    ann = pd.Timestamp(days[t]) - pd.Timedelta(days=2)
    open_.iloc[t, 0], close.iloc[t, 0], close.iloc[t + 1:, 0] = 10.5, 10.8, 11.0
    e = ed.reactions(pd.DataFrame({"ts_code": ["000001"], "known_date": [ann], "end_date": [Q[16]]}), open_, close)
    assert e.loc[0, "t0"] == t and e.loc[0, "gap"] == pytest.approx(0.05) and e.loc[0, "react"] == pytest.approx(0.10)
    p = ed.fresh_panel(e, "react", 1, close, 5)["000001"]
    assert p.iloc[:t + 1].isna().all() and p.iloc[t + 1:t + 6].notna().all() and p.iloc[t + 6:].isna().all()   # 第二天收盘才知道


def test_ordinary_days_avoid_real_reports():
    days = pd.bdate_range("2022-01-03", periods=120).strftime("%Y-%m-%d")
    close = pd.DataFrame(10.0, index=days, columns=["000001", "000002", "600000"])
    e = pd.DataFrame({"ts_code": ["000001", "000001", "000002"], "t0": [20, 52, 20]})      # 000001 挪到第 50 天,离第 52 天的财报太近
    f = ed.ordinary_days(e, close, close)
    assert sorted(zip(f["ts_code"], f["t0"])) == [("000001", 82), ("000002", 50)] and (f["gap"] == 0).all()


def test_limit_up_by_board():
    days = ["2020-08-20", "2020-08-21", "2020-08-24", "2020-08-25"]
    c = pd.DataFrame({"600000": [10, 11, 12.1, 12.2], "300001": [10, 11, 12.1, 14.52], "688001": [10, 11, 13.2, 13.2]}, index=days, dtype=float)
    u = ed.limit_up(c)
    assert u["600000"].tolist() == [False, True, True, False] and u["300001"].tolist() == [False, True, False, True] and u["688001"].tolist() == [False, False, True, False]
