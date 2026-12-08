"""市场状态验证报告的"调参日之后"样本外段。"""
import os
import sys
from datetime import date, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from services.regime_validation import format_validation_report_text, post_tuning_report

BUCKETS = ("trend_up", "high_vol", "oscillation", "trend_down")


def _rows_and_returns(n: int = 120, start: date = date(2026, 6, 1)):
    rows, rets = [], {}
    for i in range(n):
        d = (start + timedelta(days=i)).isoformat()
        b = BUCKETS[(i // 10) % 4]
        rows.append({"trade_date": d, "bucket": b})
        rets[d] = {"trend_up": 0.01, "high_vol": -0.002, "oscillation": 0.0, "trend_down": -0.01}[b]
    return rows, rets


def test_only_days_after_tuning_date_are_used():
    rows, rets = _rows_and_returns()
    out = post_tuning_report(rows, rets, tuned_at="2026-08-01")
    after = [r for r in rows if r["trade_date"] > "2026-08-01"]
    assert out["thresholds_tuned_at"] == "2026-08-01"
    assert out["sample_days"] == len(after)
    days = sum(s["days"] for s in out["layer1_internal_consistency"]["bucket_stats"])
    assert days == len(after)


def test_too_few_days_reports_error():
    rows, rets = _rows_and_returns()
    out = post_tuning_report(rows, rets, tuned_at="2026-09-20")
    assert out["sample_days"] < 20
    assert "样本太少" in out["error"]


def test_defaults_to_config_date_and_text_shows_section():
    import config

    rows, rets = _rows_and_returns()
    out = post_tuning_report(rows, rets)
    assert out["thresholds_tuned_at"] == config.REGIME_THRESHOLDS_TUNED_AT
    text = format_validation_report_text({"post_tuning": out})
    assert "样本外" in text and config.REGIME_THRESHOLDS_TUNED_AT in text
