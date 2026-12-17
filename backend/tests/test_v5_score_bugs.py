"""V5 两处算错的回归测试:单季行被重复相减;龙虎榜的 20 天从该股自己最后一次上榜那天往前数。"""
from __future__ import annotations

import sqlite3

import pytest

from services import quality_metrics_calc as qm
from services.capital_tier_v5 import _lhb_net_20d, compute_capital_tier_v5


def _r(pe, rt, rev, np_):
    return {"period_end_date": pe, "report_type": rt, "revenue": rev, "net_profit": np_, "operating_cf": None}


def _year(y, revs, kind):
    """revs 是四个季度的单季营收;利润固定为营收的一半。"""
    out, cum = [], 0
    for i, (md, v) in enumerate(zip(("03-31", "06-30", "09-30"), revs)):
        cum += v
        if "cum" in kind:
            out.append(_r(f"{y}-{md}", "quarterly", cum, cum / 2))
        if "single" in kind:
            out.append(_r(f"{y}-{md}", f"q{i + 1}", v, v / 2))
    return out


def _growth(rows):
    rows = sorted(rows, key=lambda r: r["period_end_date"], reverse=True)
    return qm._compute_growth_metrics(qm._select_quarterly_series(rows), rows)


@pytest.mark.parametrize("kind", [("cum",), ("single",), ("cum", "single")])
def test_single_quarter_growth_same_for_all_row_kinds(kind):
    # Q3 单季 100 → 110 = +10%;Q2 单季 100 → 120 = +20%
    g = _growth(_year(2024, (100, 100, 100), kind) + _year(2025, (100, 120, 110), kind))
    assert g["rev_yoy_q"] == 10.0 and g["profit_yoy_q"] == 10.0
    assert g["growth_qoq_delta"] == pytest.approx(-0.5, abs=0.01)
    assert g["latest"]["period_end_date"] == "2025-09-30"


def test_mixed_rows_last_year_only_cumulative():
    g = _growth(_year(2024, (100, 100, 100), ("cum",)) + _year(2025, (100, 120, 110), ("cum", "single")))
    assert g["rev_yoy_q"] == 10.0


@pytest.fixture()
def conn():
    c = sqlite3.connect(":memory:")
    c.executescript("""
        CREATE TABLE lhb_daily (stock_id INTEGER, trade_date TEXT, net_buy REAL);
        INSERT INTO lhb_daily VALUES (1,'2013-01-28',-37889),(2,'2026-12-10',3000),(2,'2026-12-01',2500),(2,'2026-11-01',-9000),(2,'2026-12-17',-9999);
    """)
    return c


def test_lhb_window_counts_back_from_score_date(conn):
    assert _lhb_net_20d(conn, 1, "2026-12-16") is None  # 十几年前上过榜,不算
    assert _lhb_net_20d(conn, 2, "2026-12-16") == 5500  # 不含 20 天以前的,也不含评分日之后的
    assert _lhb_net_20d(conn, 3, "2026-12-16") is None
    assert _lhb_net_20d(conn, 1) is None  # 不给评分日时用全市场最新日期,不是该股自己的


def test_stale_lhb_not_in_capital_tier(conn):
    r = compute_capital_tier_v5(1, conn, code="600519", as_of="2026-12-16")
    assert r["sub_tiers"]["lhb"] is None and "lhb" not in r["effective_weights"]
