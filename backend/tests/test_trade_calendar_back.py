"""D7 第 3 批 ⑥:往前数交易日用交易日历(services.trade_calendar.trading_days_back / prev_trading_day)。"""
from __future__ import annotations

import os
import sqlite3
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from services import trade_calendar as tc  # noqa: E402

OPEN = {"2026-11-26", "2026-11-27", "2026-11-30", "2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04"}


def test_calendar_back_and_prev(monkeypatch):
    monkeypatch.setattr(tc, "_open_dates", OPEN)
    assert tc.trading_days_back("2026-12-04", 3) == ["2026-12-02", "2026-12-03", "2026-12-04"]
    assert tc.trading_days_back("2026-12-06", 2) == ["2026-12-03", "2026-12-04"]      # 周末:截到周五
    assert tc.prev_trading_day("2026-11-30") == "2026-11-27"


def test_falls_back_to_quote_dates_before_calendar(monkeypatch, tmp_path):
    import config

    db = str(tmp_path / "q.db")
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE stock_daily_quotes (stock_id INTEGER, trade_date TEXT, close REAL)")
    c.executemany("INSERT INTO stock_daily_quotes VALUES (1, ?, 1.0)",
                  [("2026-11-20",), ("2026-11-23",), ("2026-11-24",), ("2026-11-25",)])
    c.commit()
    c.close()
    monkeypatch.setattr(config, "DB_PATH", db)
    monkeypatch.setattr(tc, "_open_dates", OPEN)
    # 日历从 11-26 开始,往前要 3 天就超出覆盖 → 按行情表里的日期
    assert tc.trading_days_back("2026-11-25", 3) == ["2026-11-23", "2026-11-24", "2026-11-25"]
    monkeypatch.setattr(tc, "_open_dates", set())
    assert tc.trading_days_back("2026-12-06", 2) == ["2026-11-24", "2026-11-25"]      # 日历表空:也按行情表
