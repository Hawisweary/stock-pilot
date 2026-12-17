"""单季序列:累计行和单季行混在一起时,不能拿单季去比累计(2026-12-16 茅台单季同比显示 -51.6%)。"""
import pytest

from services.data_processor import enrich_single_quarters_with_yoy, single_quarter_series
from services.quarterly_alerts import detect_quarterly_alerts


def row(rt, pe, rev, np, **kw):
    return {"report_type": rt, "period_end_date": pe, "revenue": rev, "operating_revenue": None,
            "net_profit_parent": np, "net_profit": None, "gross_profit": None, "operating_cf": None, **kw}


CUM = [row("quarterly", "2024-03-31", 100, 50), row("quarterly", "2024-06-30", 180, 88),
       row("quarterly", "2024-09-30", 270, 130), row("annual", "2024-12-31", 400, 190),
       row("quarterly", "2025-03-31", 110, 55), row("quarterly", "2025-06-30", 198, 97)]
SINGLE = [row("q1", "2024-03-31", 100, 50), row("q2", "2024-06-30", 80, 38), row("q2", "2025-06-30", 88, 42)]


@pytest.mark.parametrize("rows", [CUM, CUM + SINGLE, SINGLE + CUM[::-1]])
def test_same_result_with_or_without_single_rows(rows):
    q = single_quarter_series(rows)
    enrich_single_quarters_with_yoy(q)
    assert [r["period_end_date"][:7] for r in q] == ["2024-03", "2024-06", "2024-09", "2024-12", "2025-03", "2025-06"]
    assert [r["revenue"] for r in q] == [100, 80, 90, 130, 110, 88]
    assert q[-1]["revenue_yoy"] == 10.0 and q[-1]["profit_yoy"] == pytest.approx(10.5)
    assert q[0]["revenue_yoy"] is None


def test_missing_previous_cumulative_uses_single_row_or_skips():
    assert single_quarter_series([row("quarterly", "2025-06-30", 198, 97)]) == []
    q = single_quarter_series([row("quarterly", "2025-06-30", 198, 97), row("q2", "2025-06-30", 88, 42)])
    assert q[0]["revenue"] == 88


def test_revenue_uses_total_when_columns_are_swapped():
    q = single_quarter_series([
        row("quarterly", "2025-09-30", 1284, 646, operating_revenue=1309),
        row("annual", "2025-12-31", 1720, 823, operating_revenue=1688)])
    assert q[-1]["revenue"] == 1720 - 1309


def test_missing_profit_is_not_zero():
    q = single_quarter_series([row("quarterly", "2025-03-31", 100, None)])
    assert q[0]["net_profit_parent"] is None


def test_alerts_do_not_compare_full_year_with_one_quarter():
    flat = [row("quarterly", "2025-03-31", 100, 50), row("quarterly", "2025-06-30", 200, 100),
            row("quarterly", "2025-09-30", 300, 150), row("annual", "2025-12-31", 400, 200)]
    assert detect_quarterly_alerts(single_quarter_series(flat)) == []
