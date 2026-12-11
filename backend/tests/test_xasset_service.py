import pandas as pd

from services import xasset_service as xs


def test_series_stats_changes_percentile_and_staleness():
    idx = pd.bdate_range("2024-01-01", periods=300)
    s = pd.Series(range(100, 400), index=idx, dtype=float)
    today = idx[-1] + pd.Timedelta(days=1)
    r = xs.series_stats(s, "ret", "yfinance:X", today)
    assert r["last"] == 399 and r["chg_1"] == round((399 / 398 - 1) * 100, 2)
    assert r["pct_1y"] > 0.99 and not r["stale"] and r["chg_unit"] == "%"
    lvl = xs.series_stats(s, "level", "fng", today + pd.Timedelta(days=30))
    assert lvl["chg_20"] == 20 and lvl["chg_unit"] == "点" and lvl["stale"]
    assert "error" in xs.series_stats(pd.Series(dtype=float), "ret", "x", today)


def test_summary_drops_history_and_history_lookup():
    d = {"as_of": "2026-12-11", "signals": [], "categories": [
        {"name": "c", "series": [{"id": "a", "history": [["2026-01-01", 1.0], ["2026-01-02", 2.0]]}]}]}
    s = xs.summary(d)
    assert "history" not in s["categories"][0]["series"][0] and s["categories"][0]["series"][0]["spark"] == [1.0]
    assert xs.history(d, "a")["id"] == "a" and xs.history(d, "zz") is None


def test_signal_now_percentile():
    h = [[str(d.date()), 100 + (i % 2)] for i, d in enumerate(pd.bdate_range("2025-01-01", periods=100))]
    h[-1][1] = 120.0
    r = xs._signal_now({"history": h})
    assert r["chg_pct"] > 10 and r["pct"] > 0.98
