"""D29.4 大师规则:公式数值、TTM、组合模拟的成交时点和成本。"""
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))
import master_rules_study as m  # noqa: E402

T = pd.Timestamp


def _f(**kw):
    base = dict(total_profit_ttm=100.0, fin_exp_ttm=10.0, n_income_attr_p_ttm=80.0, total_cur_assets=500.0,
                total_cur_liab=200.0, money_cap=100.0, st_borr=50.0, lt_borr=100.0, bond_payable=0.0,
                non_cur_liab_due_1y=0.0, fix_assets=300.0, total_ncl=150.0, total_liab=400.0, total_assets=1000.0,
                comp_type="1", ni_y0=80.0, ni_y1=70.0, ni_y2=60.0, ni_y3=50.0, ni_y4=45.0, ni_y5=40.0)
    base.update(kw)
    return pd.DataFrame([base], index=["000001"])


def test_magic_formula_values():
    f = _f()
    r = m.magic_formula(f, pd.Series({"000001": 1000.0})).loc["000001"]
    # EBIT 110;营运资本 (500−100)−(200−50)=250;资本 550;EV 1000+150−100=1050
    assert np.isclose(r["roc"], 110 / 550) and np.isclose(r["ey"], 110 / 1050)


def test_graham_and_peg():
    f = _f()
    s = lambda v: pd.Series({"000001": v})  # noqa: E731
    g = m.graham_count(f, s(100.0), s(10.0), s(1.2), s(0.02), s(0.02), s(0.01)).loc["000001"]
    assert g["profit_5y"] and g["dividend"] and g["valuation"] and g["current_ratio"]
    assert g["growth"]          # (80+70+60)/3=70 ≥ (50+45+40)/3×1.33=59.9
    peg = m.lynch_peg(f, s(10.0)).loc["000001"]
    gr = (80 / 50) ** (1 / 3) - 1
    assert np.isclose(peg, -10 / (gr * 100))
    assert np.isnan(m.lynch_peg(_f(ni_y3=10.0), s(10.0)).loc["000001"])   # 增速 > 50% 不算


def test_fundamentals_ttm():
    rows = []
    for end, known, tp in [("2022-03-31", "2022-04-25", 20.0), ("2022-12-31", "2023-03-20", 100.0),
                           ("2023-03-31", "2023-04-25", 30.0)]:
        r = {k: 1.0 for k in sum(m.FIELDS.values(), [])}
        r.update(ts_code="000001.SZ", end_date=T(end), known_date=T(known), comp_type="1", total_profit=tp)
        rows.append(r)
    snap = pd.DataFrame(rows).set_index(["ts_code", "end_date"])
    f = m.fundamentals_on(snap, T("2023-05-04"))
    assert np.isclose(f.loc["000001", "total_profit_ttm"], 30 + 100 - 20)


def test_simulate_enters_next_day_and_charges_cost():
    days = [f"2024-01-{d:02d}" for d in range(1, 8)]
    close = pd.DataFrame({"A": [10, 10, 11, 12, 12, 12, 12.0], "B": [10.0] * 7}, index=days)
    scores = pd.DataFrame({"A": [1.0], "B": [0.0]}, index=[days[0]])
    r = m.simulate(scores, close, 1, 20)
    # 01 日定仓、02 日收盘买入:02→03 日的 +10% 算进来,01→02 不算;成交日扣买入成本
    assert r.index[0] == days[1] and np.isclose(r.loc[days[1]], -m.BUY_COST)
    assert np.isclose(r.loc[days[2]], 0.1) and np.isclose(r.loc[days[3]], 1 / 11)
