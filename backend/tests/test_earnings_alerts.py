"""业绩预告 / 快报:单位、首次消息、单季换算、只用当天能看到的数、和财报同一天的剔掉;下载脚本的断点续传。"""
import numpy as np
import pandas as pd
import pytest

from scripts import earnings_alerts_study as ea
from scripts import earnings_drift_study as ed

Q = pd.date_range("2018-03-31", periods=20, freq="QE")
T = pd.Timestamp


def _v():
    q = np.random.default_rng(3).uniform(5, 10, 20) * 1e7
    cum = pd.Series(q).groupby(Q.year).cumsum().to_numpy()
    return pd.DataFrame({"ts_code": "000001", "end_date": Q, "known_date": Q + pd.Timedelta(days=60), "n_income_attr_p": cum, "revenue": cum}), q


def _a(*rows):
    d = pd.DataFrame(rows, columns=["end_date", "known_date", "kind", "np"]).assign(ts_code="000001")
    return d.sort_values("known_date", kind="stable").reset_index(drop=True)


def test_load_alerts_units_and_window(tmp_path):
    for n in ("forecast", "express"):
        (tmp_path / "alerts" / n).mkdir(parents=True)
    f = {"ts_code": "000001.SZ", "end_date": "20221231", "net_profit_min": 100.0, "net_profit_max": 200.0}
    pd.DataFrame([{**f, "ann_date": "20230120"}, {**f, "ann_date": "20200120"}]).to_parquet(tmp_path / "alerts/forecast/20221231.parquet")
    pd.DataFrame([{"ts_code": "000001.SZ", "end_date": "20221231", "ann_date": "20230220", "n_income": 1.6e6}]).to_parquet(tmp_path / "alerts/express/20221231.parquet")
    d = ea.load_alerts(str(tmp_path))
    assert d["np"].tolist() == [1.5e6, 1.6e6] and d["kind"].tolist() == ["预告", "快报"] and d["ts_code"].eq("000001").all()   # 万元换成元;提前三年的那条不要


def test_forecast_surprise_uses_single_quarter_and_only_known_data():
    v, q = _v()
    i = 15                                                                     # 2021 年报:预告是全年累计
    a = _a((Q[i], Q[i] + pd.Timedelta(days=20), "预告", 4e8))
    e = ea.event_sets(v, a)
    r = e["预告"].iloc[0]
    d = q[4:] - q[:-4]
    single = 4e8 - q[12:15].sum()
    assert r["known_date"] == Q[i] + pd.Timedelta(days=20) and len(e["预告"]) == 1
    assert r["sue_np"] == pytest.approx((single - q[11]) / np.std(d[3:11], ddof=1))
    after = v.copy()                                                           # 预告之后才公布的财报怎么改,都不影响预告的数
    after.loc[after["known_date"] > r["known_date"], "n_income_attr_p"] *= 9
    assert ea.event_sets(after, a)["预告"].iloc[0]["sue_np"] == pytest.approx(r["sue_np"])
    s = e["财报意外"].set_index("end_date")
    assert s.loc[Q[i], "vs_alert"] == pytest.approx((q[12:16].sum() - 4e8) / s.loc[Q[i], "sd_np"]) and s["vs_alert"].notna().sum() == 1
    pd.testing.assert_series_equal(s["sue_np"], ed.events(v).set_index("end_date")["sue_np"])      # 财报自己的超预期不受预告影响


def test_first_news_and_same_day_rule():
    v, _ = _v()
    a = _a((Q[15], Q[15] + pd.Timedelta(days=20), "预告", 3e8), (Q[15], Q[15] + pd.Timedelta(days=30), "预告", 1e8), (Q[15], Q[15] + pd.Timedelta(days=50), "快报", 2.9e8),
           (Q[13], Q[12] + pd.Timedelta(days=60), "预告", 2e8), (Q[17], Q[17] + pd.Timedelta(days=70), "预告", 2e8))
    e = ea.event_sets(v, a)
    first = e["首次消息"].set_index("end_date")["known_date"]
    assert first[Q[15]] == Q[15] + pd.Timedelta(days=20) and first[Q[14]] == Q[14] + pd.Timedelta(days=60) and first[Q[17]] == Q[17] + pd.Timedelta(days=60)
    assert Q[13] not in set(e["预告"]["end_date"]) and list(e["预告"]["end_date"]).count(Q[15]) == 1    # 和上一期财报同一天发的不算;修正不算第二次
    vv = ea.with_alerts(v, a)
    assert not ((vv["end_date"] == Q[17]) & (vv["known_date"] == Q[17] + pd.Timedelta(days=70))).any()    # 财报之后才发的预告不能盖掉真数
    x = e["财报意外"].set_index("end_date")
    assert x.loc[Q[15], "np"] == 2.9e8                                         # 和最近一份比


def test_judge_with_extra_tests_is_stricter():
    r = lambda t, top: {"train": {"resid_ic": 0.02, "resid_ic_t": t, "top_net_pct": top}, "valid": {"resid_ic": 0.02, "resid_ic_t": 2.0, "top_net_pct": top}}  # noqa: E731
    rule = {"q": 0.10, "t_valid": 1.645}
    a, b = {"x": r(1.6, 0.1), "y": r(3, 0.1), "z": r(3, -0.1)}, {"x": r(1.6, 0.1), "y": r(3, 0.1), "z": r(3, -0.1)}
    ed.judge(a, rule)
    ed.judge(b, rule, extra_tests=5)
    assert [a[k]["verdict"] for k in "xyz"] == ["收下", "收下", "只会排序"] and [b[k]["verdict"] for k in "xyz"] == ["没过", "收下", "只会排序"]


def test_download_alerts_resumes_and_refreshes_recent(tmp_path):
    from scripts import stage3_download as dl

    calls = []

    class Pro:
        def forecast_vip(self, period, offset=0):
            calls.append((period, offset))
            return pd.DataFrame({"ts_code": ["000001.SZ"], "end_date": [period]}) if not offset and period < "20160101" else pd.DataFrame()

        express_vip = forecast_vip

    import services.tushare_adapter as ta
    old, ta._throttle = ta._throttle, lambda: None
    try:
        a = dl.download_alerts(Pro(), tmp_path, "20151231", False)
        assert a["forecast"]["written"] == 5 and a["forecast"]["empty"] == ["20160331"]
        calls.clear()
        b = dl.download_alerts(Pro(), tmp_path, "20151231", False)
    finally:
        ta._throttle = old
    assert b["forecast"] == {"written": 3, "skipped": 2, "empty": ["20160331"], "rows": 3} and {p for p, _ in calls} == {"20150630", "20150930", "20151231", "20160331"}
