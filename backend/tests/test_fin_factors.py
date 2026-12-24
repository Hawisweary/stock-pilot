"""按公告日的财务因子:没有未来数据、更正从更正日起生效、单季和过去四季算对、和逐日重算一致。"""
import numpy as np
import pandas as pd
import pytest

from services import fin_factors as ff

T = pd.Timestamp
Q = pd.date_range("2020-03-31", periods=16, freq="QE")


def _versions(code="000001.SZ", scale=1.0, comp="1", seed=0):
    rng = np.random.default_rng(seed)
    q = pd.DataFrame(rng.uniform(50, 100, (16, 5)) * scale, columns=["revenue", "oper_cost", "n_income", "n_income_attr_p", "n_cashflow_act"])
    q["oper_cost"] *= 0.6
    q[["n_income", "n_income_attr_p"]] *= 0.1
    c = q.groupby(Q.year).cumsum()
    c["total_assets"], c["total_hldr_eqy_exc_min_int"] = 1000 * scale + np.arange(16) * 10, 500 * scale + np.arange(16) * 5
    c["total_liab"] = c["total_assets"] - c["total_hldr_eqy_exc_min_int"]
    c["ts_code"], c["end_date"], c["known_date"], c["comp_type"] = code, Q, Q + pd.Timedelta(days=30), comp
    return c, q


def test_single_quarter_and_ttm_match_hand_calc():
    v, q = _versions()
    e = ff.compute(v).set_index("end_date")
    for i in (8, 9, 10, 11):                                                   # 四种季度都要对
        r, eq, ta = e.loc[Q[i]], v["total_hldr_eqy_exc_min_int"], v["total_assets"]
        s = lambda c, j=i: q[c].iloc[j - 3:j + 1].sum()  # noqa: E731
        assert r["rev_g"] == pytest.approx(q["revenue"][i] / q["revenue"][i - 4] - 1)
        assert r["rev_ttm_g"] == pytest.approx(s("revenue") / s("revenue", i - 4) - 1)
        assert r["np_g"] == pytest.approx((q["n_income_attr_p"][i] - q["n_income_attr_p"][i - 4]) / eq[i])
        assert r["np_acc"] == pytest.approx(r["np_g"] - (q["n_income_attr_p"][i - 1] - q["n_income_attr_p"][i - 5]) / eq[i - 1])
        assert r["roe"] == pytest.approx(s("n_income_attr_p") / ((eq[i] + eq[i - 4]) / 2))
        assert r["gpa"] == pytest.approx((s("revenue") - s("oper_cost")) / ((ta[i] + ta[i - 4]) / 2))
        assert r["accr"] == pytest.approx(-(s("n_income") - s("n_cashflow_act")) / ((ta[i] + ta[i - 4]) / 2))
    assert e.loc[Q[2], "rev_g"] != e.loc[Q[2], "rev_g"]                         # 没有上年同期 → 空


def test_correction_applies_only_from_its_own_date():
    v, q = _versions()
    fix = v[v["end_date"] == Q[4]].copy()                                      # 2021 一季报,2022 年 6 月才更正
    fix["revenue"], fix["known_date"] = fix["revenue"] * 2, T("2022-06-15")
    e = ff.compute(pd.concat([v, fix], ignore_index=True))
    days = pd.bdate_range("2022-04-20", "2022-07-20")
    p = ff.panels(e, days, ["000001.SZ"], ["rev_g"])["rev_g"]["000001.SZ"]
    base = q["revenue"][8] / q["revenue"][4] - 1
    assert p[T("2022-06-14")] == pytest.approx(base) and p[T("2022-06-15")] == pytest.approx((1 + base) / 2 - 1)
    assert np.isnan(p[T("2022-04-20")]) is np.False_ and p[T("2022-04-29")] != pytest.approx(base) and p[T("2022-05-02")] == pytest.approx(base)


def test_truncating_the_future_never_changes_the_past():
    vs = pd.concat([_versions("000001.SZ", seed=1)[0], _versions("600000.SH", 3, seed=2)[0]], ignore_index=True)
    fix = vs.sample(8, random_state=0).copy()
    fix["known_date"] += pd.Timedelta(days=200)
    fix[["revenue", "n_income_attr_p", "total_assets"]] *= 1.3
    vs = pd.concat([vs, fix], ignore_index=True)
    days, codes = pd.bdate_range("2021-01-01", "2024-06-30"), ["000001.SZ", "600000.SH"]
    full = ff.panels(ff.compute(vs), days, codes)
    for cut in ("2022-03-10", "2022-10-28", "2023-05-02"):
        part = ff.panels(ff.compute(vs[vs["known_date"] <= T(cut)]), days[days <= T(cut)], codes)
        for f in ff.FACTORS:
            pd.testing.assert_frame_equal(part[f], full[f].loc[:cut])


def test_stale_financial_and_missing_code():
    v, _ = _versions(comp="2")
    e = ff.compute(v)
    p = ff.panels(e, pd.DatetimeIndex(["2024-01-31", "2025-02-03", "2025-02-05"]), ["000001.SZ", "999999.SZ"])
    assert p["roe"]["000001.SZ"].notna().tolist() == [True, True, False]        # 2023 年报 + 400 天 = 2025-02-03
    assert p["gpa"].isna().all().all() and p["roe"]["999999.SZ"].isna().all()


def test_staging_loader_and_restated_yoy(tmp_path):
    inc = {"ts_code": "000001.SZ", "report_type": "1", "comp_type": "1", "update_flag": "1", "n_income": 1.0, "n_income_attr_p": 1.0, "oper_cost": 5.0}
    rows = {"income": [{**inc, "ann_date": a, "f_ann_date": a, "end_date": e, "revenue": r} for a, e, r in (("20230420", "20230331", 10.0), ("20240420", "20240331", 30.0))],
            "cashflow": [{**inc, "ann_date": "20240420", "f_ann_date": "20240420", "end_date": "20240331", "n_cashflow_act": 2.0}],
            "balancesheet": [{**inc, "ann_date": "20240425", "f_ann_date": "20240425", "end_date": "20240331", "total_assets": 100.0, "total_liab": 40.0, "total_hldr_eqy_exc_min_int": 60.0}],
            "fina_indicator": [{"ts_code": "000001.SZ", "ann_date": "20240420", "end_date": "20240331", "update_flag": "0", "q_sales_yoy": 25.0}]}
    for k, r in rows.items():
        (tmp_path / "fin" / k).mkdir(parents=True)
        pd.DataFrame(r).to_parquet(tmp_path / "fin" / k / "x.parquet")
    e = ff.compute(ff.load_versions(staging=str(tmp_path))).set_index("known_date")
    assert e.loc[T("2024-04-20"), "rev_g"] == 0.25                              # 去年重述过:不是 30 / 10 − 1
    assert np.isnan(e.loc[T("2024-04-20"), "lev"]) and e.loc[T("2024-04-25"), "lev"] == -0.4   # 资产负债表晚 5 天公告


def test_composite_needs_two():
    a, n = pd.DataFrame([[1.0, 2.0]]), np.nan
    c = ff.composite({"x": a, "y": pd.DataFrame([[3.0, n]])}, ["x", "y"])
    assert c.iloc[0, 0] == 2 and np.isnan(c.iloc[0, 1])


def test_study_helpers():
    from scripts import fin_factors_study as z

    q = z.bh(pd.Series({"a": 0.01, "b": 0.04, "c": 0.03, "d": 0.9}))
    assert q.round(4).to_dict() == {"a": 0.04, "b": 0.0533, "c": 0.0533, "d": 0.9}
    x = pd.DataFrame([np.arange(10.0)])
    assert z.quintiles(x, x / 100) == [-4.0, -2.0, 0.0, 2.0, 4.0]
