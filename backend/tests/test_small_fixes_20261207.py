"""12/7 次日检查后的两个小修复:调仓选不出股票按"本期无调仓"、估值快照拉到 0 行时补拉。临时 SQLite。"""
from __future__ import annotations

import os
import sqlite3
import sys
import types
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))


@pytest.fixture()
def rb(tmp_path, monkeypatch):
    import services.portfolio_svc as ps
    import services.trade_pricing as tp

    db = tmp_path / "afr.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE stocks (id INTEGER PRIMARY KEY, code TEXT, name TEXT, is_active INTEGER)")
    ps._ensure_tables(conn)
    conn.executemany("INSERT INTO portfolios (id, name, initial_cash, cash, default_strategy) VALUES (?,?,1e6,1e6,?)",
                     [(10, 'rot', 'sector_rotation'), (11, 'bad', 'momentum')])
    conn.executemany("""INSERT INTO portfolio_pending_orders (portfolio_id, kind, signal_date, execute_date, reason)
                        VALUES (?, 'rebalance', '2026-12-04', '2026-12-07', 'weekly')""", [(10,), (11,)])
    conn.commit()
    conn.close()
    monkeypatch.setattr(ps, "connect_db", lambda *a, **k: sqlite3.connect(db))
    monkeypatch.setattr(ps, "get_market_context", lambda conn: SimpleNamespace(mode="intraday", session_label="盘中"))
    monkeypatch.setattr(tp, "open_prices_ready", lambda conn, d: True)
    import services.trade_calendar as tc

    monkeypatch.setattr(tc, "_open_dates", set())
    errs = {10: "无加仓行业候选股", 11: "database is locked"}
    monkeypatch.setattr(ps, "build_from_top_n", lambda pid, **kw: {"error": errs[pid]})
    return db, ps


def test_no_pick_rebalance_is_noop_not_error(rb):
    db, ps = rb
    r = ps.execute_pending_orders_at_open(as_of="2026-12-07")
    assert [x["portfolio_id"] for x in r["rebalance_noop"]] == [10]
    assert [e["order_id"] for e in r["errors"] if e["kind"] == "rebalance"] == [2]      # 真错误照旧记
    st = dict(sqlite3.connect(db).execute("SELECT portfolio_id, status FROM portfolio_pending_orders").fetchall())
    assert st == {10: "executed", 11: "pending"}                                          # 无调仓不再每天重试


def test_valuation_snapshot_retry(tmp_path, monkeypatch):
    import subprocess

    import config
    from services import scheduler

    db = str(tmp_path / "v.db")
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE valuation_snapshots (stock_id INTEGER, as_of_date TEXT)")
    c.executemany("INSERT INTO valuation_snapshots VALUES (?, '2026-12-04')", [(i,) for i in range(1500)])
    c.commit()
    c.close()
    monkeypatch.setattr(config, "DB_PATH", db)
    calls = []
    monkeypatch.setattr(subprocess, "run", lambda args, **k: calls.append(args) or types.SimpleNamespace(
        returncode=0, stdout="估值快照: 最近交易日 20261207\n全部完成\n{'valuation': {'rows': 5289}}", stderr=""))
    monkeypatch.setattr(config, "latest_trading_date", lambda db_path=None: "2026-12-04")
    assert scheduler._valuation_snapshot_retry() == ""                                     # 够数:不补
    monkeypatch.setattr(config, "latest_trading_date", lambda db_path=None: "2026-12-07")
    assert scheduler._valuation_snapshot_retry() == "2026-12-07 原 0 行 → 5289 行"
    assert "--skip-quotes" in calls[0] and "--skip-valuation" not in calls[0]
