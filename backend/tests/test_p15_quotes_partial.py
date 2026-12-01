"""P15 第二批:当天行情不全时退回上一个完整交易日,每日任务记 partial、不入队新单。

11/30 Tushare 步超时,只写进 13 行当天行情;latest_trading_date 取 MAX(trade_date) 得 11/30,
下游评分全按只有 13 行的日子算,状态还记 ok。
"""
from __future__ import annotations

import sqlite3
import sys
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import config  # noqa: E402


@pytest.fixture()
def qdb(tmp_path):
    path = tmp_path / "q.db"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE stock_daily_quotes (stock_id INTEGER, trade_date TEXT, close REAL)")
    conn.execute("CREATE TABLE trade_calendar (cal_date TEXT, is_open INTEGER)")
    conn.commit()
    conn.close()
    return path


def _fill(path, day, n, close=10.0):
    conn = sqlite3.connect(path)
    conn.executemany("INSERT INTO stock_daily_quotes VALUES (?,?,?)", [(i, day, close) for i in range(n)])
    conn.commit()
    conn.close()


def test_partial_latest_day_falls_back(qdb):
    for d in ("2026-11-25", "2026-11-26", "2026-11-27"):
        _fill(qdb, d, 100)
    _fill(qdb, "2026-11-30", 13)  # 回归:11/30 只入库 13 行
    assert config.latest_trading_date(str(qdb)) == "2026-11-27"


def test_full_latest_day_is_used(qdb):
    for d in ("2026-11-26", "2026-11-27"):
        _fill(qdb, d, 100)
    _fill(qdb, "2026-11-30", 97)  # 少几只停牌照常算完整
    assert config.latest_trading_date(str(qdb)) == "2026-11-30"


def test_two_bad_days_in_a_row(qdb):
    _fill(qdb, "2026-11-26", 100)
    _fill(qdb, "2026-11-27", 30)
    _fill(qdb, "2026-11-30", 5)
    assert config.latest_trading_date(str(qdb)) == "2026-11-26"


def test_null_close_rows_do_not_count(qdb):
    _fill(qdb, "2026-11-27", 100)
    _fill(qdb, "2026-11-30", 100, close=None)
    assert config.latest_trading_date(str(qdb)) == "2026-11-27"


def test_empty_table_returns_today(qdb):
    assert config.latest_trading_date(str(qdb)) == date.today().strftime("%Y-%m-%d")


# ── 每日任务 ────────────────────────────────────────────────────────────────


@pytest.fixture()
def sched(qdb, monkeypatch):
    import services.scheduler as sc
    import services.trade_calendar as tc

    monkeypatch.setattr(sc, "DB_PATH", str(qdb))
    monkeypatch.setattr(tc, "_open_dates", set())  # 空日历退化为周一到周五
    return sc


def test_quotes_incomplete_reports_today_rows(sched, qdb):
    _fill(qdb, "2026-11-27", 100)
    _fill(qdb, "2026-11-30", 13)
    target = config.latest_trading_date(str(qdb))
    assert sched._quotes_incomplete(target, today=date(2026, 11, 30)) == 13


def test_quotes_not_published_yet_is_incomplete(sched, qdb):
    _fill(qdb, "2026-11-27", 100)  # 重试一小时后仍没发布:当天 0 行
    assert sched._quotes_incomplete("2026-11-27", today=date(2026, 11, 30)) == 0


def test_complete_day_or_non_trading_day_is_fine(sched, qdb):
    assert sched._quotes_incomplete("2026-11-30", today=date(2026, 11, 30)) is None
    assert sched._quotes_incomplete("2026-11-27", today=date(2026, 11, 29)) is None  # 周日


def test_daily_ok_markers(sched):
    assert sched.daily_ok("2026-12-01→2026-12-01 自动任务: 行情同步[tushare](ok) 估值(5000)")
    assert not sched.daily_ok("2026-11-30→2026-11-30 自动任务: 行情tushare失败:tushare 超时1200s 行情同步[fallback]")
    assert not sched.daily_ok("2026-11-30→2026-11-27 自动任务: ⚠️当日行情不全(13行),按上一完整交易日计算,不入队新单 ")
