"""第 3 批摸底发现的 5 个小问题(2026-12-04 修):风险分流动性窗口、情绪分历史窗口、周 / 月 K 聚合、
波动预测换手率(在 test_volatility_forecast 里)、持有交易日数。不联网,临时 SQLite。"""
from __future__ import annotations

import os
import sqlite3
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))


def _quotes_db(path: str, rows: list[tuple]) -> sqlite3.Connection:
    c = sqlite3.connect(path)
    c.executescript("""
        CREATE TABLE stocks (id INTEGER PRIMARY KEY, code TEXT, is_active INTEGER);
        CREATE TABLE stock_daily_quotes (stock_id INTEGER, trade_date TEXT, close REAL, volume REAL, amount REAL,
                                         turnover REAL);
        CREATE TABLE comprehensive_scores (stock_id INTEGER, calc_date TEXT, max_drawdown_60d REAL, volatility_20d REAL);
    """)
    c.executemany("INSERT INTO stocks VALUES (?,?,1)", [(1, "000001"), (2, "000002")])
    c.executemany("INSERT INTO stock_daily_quotes VALUES (?,?,?,?,?,?)", rows)
    c.commit()
    return c


def test_risk_liquidity_uses_recent_20_days(tmp_path, monkeypatch):
    import config
    from services import risk_scorer as rs

    days = [f"2026-{m:02d}-{d:02d}" for m in (9, 10, 11) for d in range(1, 21)]   # 60 个"交易日"
    rows = []
    for i, d in enumerate(days):
        px = 10 + (i % 5) * 0.1                                                    # 两只走势完全相同
        early = i < 40
        rows.append((1, d, px, 1e5, 1e9 if early else 1e6, 1.0))                   # 1:早期成交大、最近小
        rows.append((2, d, px, 1e5, 1e6 if early else 1e9, 1.0))                   # 2:反过来
    db = str(tmp_path / "r.db")
    _quotes_db(db, rows).close()
    monkeypatch.setattr(rs, "DB_PATH", db)
    monkeypatch.setattr(config, "DB_PATH", db)
    got = {}
    monkeypatch.setattr(rs, "upsert_dimension_score", lambda sid, dim, v, calc_date=None: got.__setitem__(sid, v))
    assert rs.compute_all_risk_scores("2026-11-20") == 2
    assert got[2] > got[1]                     # 最近 20 天成交额大的流动性分更高(以前取最早 20 天,结论相反)


def test_sentiment_history_cut_at_calc_date(tmp_path):
    from services.sentiment_scorer import _load_quote_hist

    rows = [(1, f"2026-11-{d:02d}", 10.0, 1e5, 1e6, 1.0) for d in range(1, 29)]
    c = _quotes_db(str(tmp_path / "s.db"), rows)
    c.row_factory = sqlite3.Row
    h = _load_quote_hist(c, "2026-11-15")
    assert max(r["trade_date"] for r in h[1]) == "2026-11-15"                     # 不含计算日之后
    assert len(h[1]) == 15


def test_weekly_monthly_aggregation():
    from api.realtime import _aggregate_bars

    daily = [  # 2026-11-30 周一 … 12-04 周五、12-07 周一
        {"date": "2026-11-27", "open": 9, "high": 9.5, "low": 8.8, "close": 9.2, "volume": 50},
        {"date": "2026-11-30", "open": 10, "high": 11, "low": 9.5, "close": 10.5, "volume": 100},
        {"date": "2026-12-01", "open": 10.5, "high": 12, "low": 10, "close": 11, "volume": 200},
        {"date": "2026-12-04", "open": 11, "high": 11.5, "low": 9, "close": 9.8, "volume": 300},
        {"date": "2026-12-07", "open": 9.8, "high": 10, "low": 9.6, "close": 9.9, "volume": None},
    ]
    w = _aggregate_bars(daily, "1w")
    assert [b["date"] for b in w] == ["2026-11-27", "2026-12-04", "2026-12-07"]
    assert w[1] == {"date": "2026-12-04", "open": 10, "high": 12, "low": 9, "close": 9.8, "volume": 600}
    m = _aggregate_bars(daily, "1m")
    assert [b["date"] for b in m] == ["2026-11-30", "2026-12-07"]
    assert m[0]["open"] == 9 and m[0]["close"] == 10.5 and m[0]["volume"] == 150
    assert m[1]["high"] == 12 and m[1]["low"] == 9 and m[1]["volume"] == 500


def test_count_trading_days_uses_calendar(monkeypatch):
    from services import portfolio_svc as svc
    from services import trade_calendar as tc

    monkeypatch.setattr(tc, "_open_dates", {"2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04"})
    # 盘中 12-04 行情还没入库,也算进去(以前数行情表,会少 1 天)
    assert svc._count_trading_days("2026-12-01", "2026-12-04") == 3
    assert svc._count_trading_days("2026-12-04", "2026-12-04") == 0
    assert svc._count_trading_days("2026-11-28", "2026-12-07") == 4                # 周末、没在日历里的日子不算
