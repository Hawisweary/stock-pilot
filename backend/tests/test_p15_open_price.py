"""P15 第二批:模拟盘开盘成交只用执行日当天的开盘价。

开盘任务北京 09:35 执行,当天行情 15:30 才入库。以前 `_get_open_price` 找不到当天就退回"库内最新一天",
11/30 的 11 笔调仓都按 11/27 的开盘价成交(trade_journal.quote_date=11/27)。现在:
库内当天 → 腾讯实时行情(必须是当天的)→ 都没有就拒绝;开盘任务整批顺延到下次按当日开盘价补执行。
"""
from __future__ import annotations

import sqlite3
import sys
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import services.trade_pricing as tp  # noqa: E402

CN = ZoneInfo("Asia/Shanghai")


@pytest.fixture()
def qdb(tmp_path):
    conn = sqlite3.connect(tmp_path / "q.db")
    conn.execute("CREATE TABLE stock_daily_quotes (stock_id INTEGER, trade_date TEXT, open REAL, close REAL)")
    conn.executemany(
        "INSERT INTO stock_daily_quotes VALUES (1,?,?,?)",
        [("2026-11-26", 6.40, 6.50), ("2026-11-27", 6.60, 6.55)],
    )
    conn.commit()
    yield conn
    conn.close()


def _ctx(day="2026-11-30"):
    return tp.MarketContext(
        datetime.fromisoformat(f"{day}T09:35:00").replace(tzinfo=CN), day, "2026-11-27",
        "intraday", True, None, "盘中",
    )


def _rt(open_px, qtime="20261130093500"):
    return {"price": open_px, "open": open_px, "limit_up": 7.26, "limit_down": 5.94, "quote_time": qtime}


def _quote(conn, *, rt=None, as_of="2026-11-30", for_display=False, monkeypatch=None):
    monkeypatch.setattr(tp, "_fetch_realtime", lambda code: rt)
    return tp.resolve_trade_price(
        "600742", 1, "buy", conn, ctx=_ctx(), price_mode="open", as_of_trade_date=as_of, for_display=for_display,
    )


def test_no_same_day_open_refuses_instead_of_previous_day(qdb, monkeypatch):
    q = _quote(qdb, rt=None, monkeypatch=monkeypatch)
    assert q.error and "开盘价未就绪" in q.error
    assert q.price == 0 and q.quote_date != "2026-11-27"  # 回归:以前按 11/27 开盘价成交


def test_realtime_open_of_today_is_used(qdb, monkeypatch):
    q = _quote(qdb, rt=_rt(6.70), monkeypatch=monkeypatch)
    assert q.error is None
    assert q.raw_price == 6.70 and q.quote_date == "2026-11-30" and q.source == "open"
    assert q.limit_up == 7.26  # 涨跌停价来自实时行情


def test_stale_realtime_quote_is_rejected(qdb, monkeypatch):
    q = _quote(qdb, rt=_rt(6.60, qtime="20261127150003"), monkeypatch=monkeypatch)  # 休市时腾讯返回最后交易日
    assert q.error and "开盘价未就绪" in q.error


def test_suspended_stock_zero_open_refused(qdb, monkeypatch):
    q = _quote(qdb, rt=_rt(0), monkeypatch=monkeypatch)
    assert q.error and "开盘价未就绪" in q.error


def test_db_row_for_execute_date_wins(qdb, monkeypatch):
    """过期单补执行:执行日行情已入库,按执行日开盘价,不去拿实时行情。"""
    monkeypatch.setattr(tp, "_fetch_realtime", lambda code: pytest.fail("不应请求实时行情"))
    q = tp.resolve_trade_price(
        "600742", 1, "sell", qdb, ctx=_ctx(), price_mode="open", as_of_trade_date="2026-11-26",
    )
    assert q.error is None and q.raw_price == 6.40 and q.quote_date == "2026-11-26"


def test_display_mode_keeps_fallback(qdb, monkeypatch):
    q = _quote(qdb, rt=None, for_display=True, monkeypatch=monkeypatch)
    assert q.error is None and q.raw_price > 0  # 估值 / 预览照旧可退回最新价


def test_open_prices_ready(qdb, monkeypatch):
    monkeypatch.setattr(tp, "_now_cn", lambda: datetime(2026, 11, 30, 9, 35, tzinfo=CN))
    monkeypatch.setattr(tp, "_fetch_realtime", lambda code: None)
    assert tp.open_prices_ready(qdb, "2026-11-27") is True  # 库内已有
    assert tp.open_prices_ready(qdb, "2026-11-30") is False  # 库内没有、实时也没有
    monkeypatch.setattr(tp, "_fetch_realtime", lambda code: _rt(1500.0))
    assert tp.open_prices_ready(qdb, "2026-11-30") is True
    monkeypatch.setattr(tp, "_fetch_realtime", lambda code: _rt(1500.0, qtime="20261127150003"))
    assert tp.open_prices_ready(qdb, "2026-11-30") is False


# ── 开盘任务:开盘价未就绪时整批顺延 ──────────────────────────────────────────


@pytest.fixture()
def morning(tmp_path, monkeypatch):
    import services.portfolio_svc as ps

    db = tmp_path / "afr.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE stocks (id INTEGER PRIMARY KEY, code TEXT, name TEXT, is_active INTEGER)")
    conn.execute("INSERT INTO stocks VALUES (1, '300806', '甲', 1)")
    ps._ensure_tables(conn)
    conn.execute(
        "INSERT INTO portfolios (id, name, initial_cash, cash, default_strategy) VALUES (10, 'm', 1e6, 1e6, 'momentum')"
    )
    conn.execute(
        "INSERT INTO portfolio_lots (portfolio_id, stock_id, shares, avg_cost, buy_date) VALUES (10, 1, 600, 10, '2026-11-10')"
    )
    for signal, execute in [("2026-11-26", "2026-11-27"), ("2026-11-27", "2026-11-30")]:
        conn.execute(
            """INSERT INTO portfolio_pending_orders (portfolio_id, kind, signal_date, execute_date, code, shares, reason)
               VALUES (10, 'momentum_sell', ?, ?, '300806', 300, 'momentum_crash')""",
            (signal, execute),
        )
    conn.commit()
    conn.close()
    monkeypatch.setattr(ps, "connect_db", lambda *a, **k: sqlite3.connect(db))
    monkeypatch.setattr(ps, "get_market_context", lambda conn: SimpleNamespace(mode="intraday", session_label="盘中"))
    traded: list[str] = []
    monkeypatch.setattr(ps, "trade", lambda pid, code, action, shares, **kw: traded.append(kw["as_of_trade_date"]) or {"price": 10.0})
    monkeypatch.setattr(ps, "_orphan_sell_reason", lambda conn, row: None)
    import services.trade_calendar as tc

    monkeypatch.setattr(tc, "_open_dates", set())  # 不读真实库(CI 无 afr.db):空日历退化为周一到周五
    return db, ps, traded


def _statuses(db):
    c = sqlite3.connect(db)
    try:
        return dict(c.execute("SELECT execute_date, status FROM portfolio_pending_orders").fetchall())
    finally:
        c.close()


def test_today_orders_deferred_when_open_not_ready(morning, monkeypatch):
    db, ps, traded = morning
    monkeypatch.setattr(tp, "open_prices_ready", lambda conn, d: False)
    r = ps.execute_pending_orders_at_open(as_of="2026-11-30")
    assert traded == ["2026-11-27"]  # 过期单照常按自己的执行日补
    assert _statuses(db) == {"2026-11-27": "executed", "2026-11-30": "pending"}
    assert any(e["kind"] == "deferred" and "顺延" in e["error"] for e in r["errors"])


def test_today_orders_execute_when_open_ready(morning, monkeypatch):
    db, ps, traded = morning
    monkeypatch.setattr(tp, "open_prices_ready", lambda conn, d: True)
    r = ps.execute_pending_orders_at_open(as_of="2026-11-30")
    assert traded == ["2026-11-27", "2026-11-30"]
    assert _statuses(db) == {"2026-11-27": "executed", "2026-11-30": "executed"}
    assert not any(e["kind"] == "deferred" for e in r["errors"])
