"""P15 第二批:龙虎榜周度同步改为按日拉全市场;逐只补历史时同一日期只请求一次、已入库的跳过。"""
from __future__ import annotations

import sqlite3
import sys
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import services.lhb_sync as lhb  # noqa: E402


def _item(d: str, code: str, net: float = 1.0) -> dict:
    return {"date": d, "code": code, "name": code, "close": 10.0, "net_buy": net,
            "buy_amount": 2.0, "sell_amount": 1.0, "deal_amount": 3.0,
            "change_pct": 1.0, "turnover_pct": 2.0, "reason": "涨幅偏离"}


@pytest.fixture()
def db(tmp_path, monkeypatch):
    path = tmp_path / "afr.db"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE stocks (id INTEGER PRIMARY KEY, code TEXT, is_active INTEGER)")
    conn.executemany("INSERT INTO stocks VALUES (?,?,1)", [(1, "000001"), (2, "600519"), (3, "300750")])
    conn.commit()
    conn.close()
    monkeypatch.setattr(lhb, "DB_PATH", str(path))
    return path


def _rows(path, table="lhb_daily"):
    conn = sqlite3.connect(path)
    try:
        if table == "lhb_daily":
            return sorted(conn.execute("SELECT stock_id, trade_date FROM lhb_daily").fetchall())
        return sorted(conn.execute(f"SELECT trade_date, code FROM {table}").fetchall())
    finally:
        conn.close()


def test_recent_days_one_request_per_weekday(db, monkeypatch):
    calls: list[str] = []
    board = {
        "2026-11-27": [_item("2026-11-27", "000001"), _item("2026-11-27", "999999")],
        "2026-11-25": [_item("2026-11-25", "600519")],
    }

    def fake_fetch(d):
        calls.append(d)
        return board.get(d, [])

    monkeypatch.setattr(lhb, "_fetch_daily_eastmoney", fake_fetch)
    monkeypatch.setattr(lhb, "_list_dates_eastmoney", lambda *a: pytest.fail("不应逐只拉日期"))
    # 2026-11-28 是周六:往前 10 个自然日 = 11/19–11/28,其中工作日 7 个(11/19、20、23–27)
    r = lhb.sync_lhb_recent_days(days=10, sleep_ms=0, today=date(2026, 11, 28))
    assert len(calls) == 7 and len(set(calls)) == 7
    assert all(date.fromisoformat(d).weekday() < 5 for d in calls)
    assert r["days_scanned"] == 7 and r["days_with_data"] == 2 and r["rows_written"] == 3
    assert _rows(db) == [(1, "2026-11-27"), (2, "2026-11-25")]  # 非跟踪池的 999999 不进 lhb_daily
    assert ("2026-11-27", "999999") in _rows(db, "lhb_market_daily")  # 全市场表照存


def test_recent_days_all_failed_raises(db, monkeypatch):
    def boom(d):
        raise ConnectionError("eastmoney down")

    monkeypatch.setattr(lhb, "_fetch_daily_eastmoney", boom)
    with pytest.raises(RuntimeError, match="全部失败"):
        lhb.sync_lhb_recent_days(days=5, sleep_ms=0, today=date(2026, 11, 27))


def test_recent_days_no_board_is_not_error(db, monkeypatch):
    monkeypatch.setattr(lhb, "_fetch_daily_eastmoney", lambda d: [])
    r = lhb.sync_lhb_recent_days(days=3, sleep_ms=0, today=date(2026, 11, 27))
    assert r["days_with_data"] == 0 and r["errors"] == []


def test_watchlist_fetches_each_day_once_and_skips_existing(db, monkeypatch):
    lhb.ensure_lhb_table()
    conn = sqlite3.connect(db)
    conn.execute("INSERT INTO lhb_daily (stock_id, trade_date, code) VALUES (2, '2026-11-20', '600519')")
    conn.commit()
    conn.close()

    dates = {"000001": ["2026-11-25", "2026-11-20"], "600519": ["2026-11-25", "2026-11-20"], "300750": []}
    board = {
        "2026-11-25": [_item("2026-11-25", "000001"), _item("2026-11-25", "600519")],
        "2026-11-20": [_item("2026-11-20", "000001"), _item("2026-11-20", "600519")],
    }
    fetches: list[str] = []

    def fake_fetch(d):
        fetches.append(d)
        return board[d]

    monkeypatch.setattr(lhb, "_fetch_daily_eastmoney", fake_fetch)
    monkeypatch.setattr(lhb, "_list_dates_eastmoney", lambda code, n: dates[code])
    r = lhb.sync_lhb_watchlist(sleep_ms=0)
    assert sorted(fetches) == ["2026-11-20", "2026-11-25"]  # 每个日期只拉一次
    assert r["skipped_existing"] == 1 and r["rows_written"] == 3 and r["day_fetches"] == 2
    assert _rows(db) == [(1, "2026-11-20"), (1, "2026-11-25"), (2, "2026-11-20"), (2, "2026-11-25")]
