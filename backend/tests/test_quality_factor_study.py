"""D29.3 财报质量指标:时点(不用未公告 / 未来更正)、同比、排除金融、过期报告期。"""
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))
import quality_factor_study as q  # noqa: E402

T = pd.Timestamp


def _row(code, end, known, comp="1", **kw):
    base = dict(n_income=100.0, revenue=1000.0, oper_cost=600.0, rd_exp=50.0, n_cashflow_act=120.0,
                total_assets=2000.0, accounts_receiv=200.0, notes_receiv=0.0, inventories=300.0, r_and_d=10.0)
    base.update(kw)
    return dict(ts_code=code, end_date=T(end), known_date=T(known), comp_type=comp, **base)


def _versions():
    rows = [
        _row("000001.SZ", "2022-12-31", "2023-03-20"),
        _row("000001.SZ", "2023-12-31", "2024-03-20", accounts_receiv=300.0, revenue=1100.0, n_cashflow_act=50.0),
        _row("000001.SZ", "2023-12-31", "2024-08-01", n_cashflow_act=500.0),          # 之后的更正
        _row("600000.SH", "2023-12-31", "2024-03-25", comp="2"),                       # 银行
        _row("000002.SZ", "2021-12-31", "2022-03-20"),                                 # 过期
    ]
    return pd.DataFrame(rows)


def test_pit_uses_only_announced_versions():
    v = _versions()
    s = q.pit_snapshot(v, T("2024-06-03"))
    assert s.loc[("000001.SZ", T("2023-12-31")), "n_cashflow_act"] == 50.0
    s2 = q.pit_snapshot(v, T("2024-09-02"))
    assert s2.loc[("000001.SZ", T("2023-12-31")), "n_cashflow_act"] == 500.0
    assert ("000001.SZ", T("2023-12-31")) not in q.pit_snapshot(v, T("2024-03-19")).index


def test_metrics_values_and_exclusions():
    v = _versions()
    m = q.metrics_on(q.pit_snapshot(v, T("2024-06-03")), T("2024-06-03"))
    assert list(m.index) == ["000001"]                    # 银行排除、过期报告期排除
    r = m.loc["000001"]
    assert np.isclose(r["accruals"], -(100 - 50) / 2000)  # 年报,年化 1
    assert np.isclose(r["cash_conv"], 0.5)
    assert np.isclose(r["ar_gap"], -((300 / 200 - 1) - (1100 / 1000 - 1)))
    assert np.isclose(r["inv_gap"], 0.0)


def test_quarter_annualization():
    rows = [_row("000003.SZ", "2023-12-31", "2024-03-20"),
            _row("000003.SZ", "2024-03-31", "2024-04-25", n_income=30.0, n_cashflow_act=10.0)]
    v = pd.DataFrame(rows)
    m = q.metrics_on(q.pit_snapshot(v, T("2024-05-06")), T("2024-05-06"))
    assert np.isclose(m.loc["000003", "accruals"], -(30 - 10) / 2000 * 4)
