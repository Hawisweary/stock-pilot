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


def test_valuation_tier_not_shifted_by_writeback():
    """估值档只认估值引擎 ≤ 评分日的分;val_score 里写回的"档位 × 25"不能再被当成分数(1 档 → 75 → 2 档)。"""
    from services import v5_scorer as v5

    c = sqlite3.connect(":memory:")
    c.executescript("""CREATE TABLE valuation_scores (stock_id INT, date TEXT, composite_score REAL);
        INSERT INTO valuation_scores VALUES (1,'2026-12-16',65),(1,'2026-12-18',20);""")
    assert v5._valuation_pct(c, 1, "2026-12-17") == 65
    assert v5._valuation_pct(c, 1, None) == 20
    assert v5._valuation_pct(c, 2, None) is None
    tier = v5.pct_to_tier(65)
    assert tier == 1 and v5.pct_to_tier(v5.tier_to_pct(tier)) == 2  # 写回再读会抬一档,所以不能先读它


def test_loss_company_quality_tier():
    """亏损公司:现金流为负给最低档(以前负负得正判成好),为正给中间档(以前一律判差)。"""
    row = lambda np, cfo: {"net_profit": np, "operating_cf": cfo, "revenue": 100.0}
    assert qm._quality_tier_from_row(row(-1.0, -5.0)) == -2
    assert qm._quality_tier_from_row(row(-1.0, 5.0)) == 0
    assert qm._quality_tier_from_row(row(10.0, 20.0)) == 1
    assert qm._quality_tier_from_row(row(10.0, -20.0)) == -2
    assert qm._quality_tier_from_row(row(-1.0, None)) is None


def test_score_history_keeps_zero_scores():
    # 估值引擎给 0.0 的股票,以前 `x or 回退` 把 0.0 当成没有值,val_score 写成 NULL、F008 缺行
    import inspect

    from services import score_history_expand as she

    assert she._first(0.0, lambda: 55.0) == 0.0
    assert she._first(None, lambda: 55.0) == 55.0
    assert she._first(None, lambda: None) is None
    src = inspect.getsource(she.expand_score_history)
    assert ") or fv.get(" not in src and "or _dim(" not in src
