"""模拟盘送转 / 分红(services/corporate_actions)。不联网(假 Tushare),临时 SQLite。"""
from __future__ import annotations

import os
import sqlite3
import sys

import pandas as pd
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from services import corporate_actions as ca  # noqa: E402
from services import portfolio_svc as svc  # noqa: E402


@pytest.fixture
def conn(tmp_path):
    c = sqlite3.connect(str(tmp_path / "t.db"))
    c.execute("CREATE TABLE stocks (id INTEGER PRIMARY KEY, code TEXT UNIQUE, name TEXT, is_active INTEGER DEFAULT 1)")
    c.executemany("INSERT INTO stocks (id, code, name) VALUES (?,?,?)", [(1, "000001", "甲"), (2, "600519", "乙")])
    svc._ensure_tables(c)
    c.execute("INSERT INTO portfolios (id, name, initial_cash, cash, created_at) VALUES (7, 'p', 100000, 1000, '2026-01-01')")
    # 股票 1 两批:11-20 买 1000 股 @10、12-02 买 500 股 @11;股票 2:11-25 买 100 股 @1500
    c.executemany("INSERT INTO portfolio_lots (portfolio_id, stock_id, shares, avg_cost, buy_date) VALUES (?,?,?,?,?)",
                  [(7, 1, 1000, 10.0, "2026-11-20"), (7, 1, 500, 11.0, "2026-12-02"), (7, 2, 100, 1500.0, "2026-11-25")])
    svc._sync_positions_from_lots(c, 7)
    ca.ensure_tables(c)
    c.commit()
    return c


def _event(c, sid, ex, cash=0.0, bonus=0.0, transfer=0.0):
    c.execute("INSERT INTO stock_ex_rights (stock_id, ex_date, cash_div, bonus_ratio, transfer_ratio) VALUES (?,?,?,?,?)",
              (sid, ex, cash, bonus, transfer))


def test_bonus_and_dividend_applied_once(conn):
    ca._start_date(conn, "2026-12-01")                            # 启用日
    _event(conn, 1, "2026-12-02", cash=0.5, bonus=3, transfer=1)  # 每 10 股送 3 转 1、每股派 0.5
    _event(conn, 2, "2026-12-03", cash=20.0)                       # 每股派 20
    r = ca.apply_corporate_actions(conn, "2026-12-03")
    conn.commit()
    got = {(a["code"], a["ex_date"]): a for a in r["applied"]}
    a = got[("000001", "2026-12-02")]
    assert a["shares_before"] == 1000 and a["shares_added"] == 400 and a["cash"] == 500.0   # 12-02 当天买的 500 股不算
    assert got[("600519", "2026-12-03")]["cash"] == 2000.0
    lots = conn.execute("SELECT shares, avg_cost, buy_date FROM portfolio_lots WHERE stock_id=1 ORDER BY buy_date").fetchall()
    assert lots[0] == (1400, pytest.approx(10.0 * 1000 / 1400, abs=1e-4), "2026-11-20")       # 总成本不变
    assert lots[1] == (500, 11.0, "2026-12-02")
    assert conn.execute("SELECT cash FROM portfolios WHERE id=7").fetchone()[0] == pytest.approx(1000 + 500 + 2000)
    pos = dict(conn.execute("SELECT stock_id, shares FROM portfolio_positions WHERE portfolio_id=7").fetchall())
    assert pos == {1: 1900, 2: 100}
    j = conn.execute("SELECT action, shares, price, cash_delta FROM trade_journal ORDER BY id").fetchall()
    assert ("DIVIDEND", 1000, 0.5, 500.0) in j and ("BONUS", 400, 0.4, 0.0) in j and ("DIVIDEND", 100, 20.0, 2000.0) in j
    # 再跑一次不重复
    assert ca.apply_corporate_actions(conn, "2026-12-03")["applied"] == []
    assert conn.execute("SELECT cash FROM portfolios WHERE id=7").fetchone()[0] == pytest.approx(3500)


def test_events_before_start_not_retroactive(conn):
    _event(conn, 1, "2026-11-25", cash=1.0)                        # 启用前的历史除权
    r = ca.apply_corporate_actions(conn, "2026-12-03")             # 第一次运行:启用日 = 12-03
    assert r["start_date"] == "2026-12-03" and r["applied"] == []
    assert conn.execute("SELECT cash FROM portfolios WHERE id=7").fetchone()[0] == 1000


def test_turtle_stop_kept_through_resync(conn):
    conn.execute("UPDATE portfolio_positions SET turtle_stop_price=9.0 WHERE stock_id=1")
    ca._start_date(conn, "2026-12-01")
    _event(conn, 1, "2026-12-02", bonus=10)
    ca.apply_corporate_actions(conn, "2026-12-02")
    assert conn.execute("SELECT turtle_stop_price FROM portfolio_positions WHERE stock_id=1").fetchone()[0] == 9.0


def test_fifo_stats_include_bonus_and_dividend():
    from services.portfolio_analytics import _journal_stats
    from services.portfolio_performance import _per_stock_realized
    from services.trading_rules import COMMISSION, STAMP_TAX

    journal = [
        {"trade_date": "2026-11-20", "code": "000001", "action": "BUY", "shares": 1000, "price": 10.0},
        {"trade_date": "2026-12-02", "code": "000001", "action": "DIVIDEND", "shares": 1000, "price": 0.5},
        {"trade_date": "2026-12-02", "code": "000001", "action": "BONUS", "shares": 1000, "price": 1.0},   # 10 送 10
        {"trade_date": "2026-12-10", "code": "000001", "action": "SELL", "shares": 2000, "price": 6.0},
    ]
    cost = 10.0 * (1 + COMMISSION) * 1000
    proceeds = 6.0 * (1 - COMMISSION - STAMP_TAX) * 2000
    expect = round(proceeds - cost + 500, 2)
    s = _journal_stats(journal)
    assert s["realized_pnl"] == pytest.approx(expect, abs=0.02) and s["closed_trades"] == 1
    assert _per_stock_realized(journal)["000001"]["realized"] == pytest.approx(expect, abs=0.02)


def test_sync_dividends_units(conn):
    class Pro:
        calls = []

        def dividend(self, ex_date):
            self.calls.append(ex_date)
            if ex_date != "20261207":
                return pd.DataFrame()
            return pd.DataFrame([
                {"ts_code": "000001.SZ", "div_proc": "实施", "stk_div": 0.4, "stk_bo_rate": float("nan"),
                 "stk_co_rate": 0.4, "cash_div": 0.3, "cash_div_tax": 0.3, "ann_date": "20261130"},
                {"ts_code": "600519.SH", "div_proc": "实施", "stk_div": 0.0, "stk_bo_rate": None, "stk_co_rate": None,
                 "cash_div": 20.0, "cash_div_tax": 21.5, "ann_date": "20261130"},
                {"ts_code": "999999.SZ", "div_proc": "实施", "stk_div": 0.0, "cash_div_tax": 1.0},
            ])

    pro = Pro()
    s = ca.sync_dividends(conn, pro, ["2026-12-04", "20261207"])
    assert pro.calls == ["20261204", "20261207"] and s["events"] == 2 and s["unknown_stock"] == 1
    rows = dict((r[0], r[1:]) for r in conn.execute(
        "SELECT stock_id, ex_date, cash_div, bonus_ratio, transfer_ratio, source FROM stock_ex_rights").fetchall())
    assert rows[1] == ("2026-12-07", 0.3, 0.0, 4.0, "tushare")      # 每股转增 0.4 → 每 10 股 4
    assert rows[2] == ("2026-12-07", 21.5, 0.0, 0.0, "tushare")     # 税前


def test_window_days(monkeypatch):
    from services import trade_calendar as tc

    days = {f"2026-12-{d:02d}" for d in (1, 2, 3, 4, 7, 8, 9, 10, 11, 14)} | {"2026-11-27", "2026-11-30"}
    monkeypatch.setattr(tc, "_open_dates", days)
    w = ca._window_days("2026-12-04", back=2, forward=3)
    assert w == ["2026-12-02", "2026-12-03", "2026-12-04", "2026-12-07", "2026-12-08", "2026-12-09"]


def test_pending_orders_scaled_on_bonus(conn):
    ca._start_date(conn, "2026-12-01")
    conn.executemany(
        """INSERT INTO portfolio_pending_orders (portfolio_id, kind, signal_date, execute_date, status, code, shares)
           VALUES (7, ?, ?, ?, ?, ?, ?)""",
        [("turtle_exit", "2026-12-01", "2026-12-02", "pending", "000001", 1000),    # 除权日当天执行:放大
         ("turtle_exit", "2026-11-28", "2026-12-01", "pending", "000001", 300),     # 除权前执行日:不动
         ("turtle_exit", "2026-12-01", "2026-12-02", "done", "000001", 200),        # 已执行:不动
         ("rebalance", "2026-12-01", "2026-12-02", "pending", None, None)])         # 无代码:不动
    _event(conn, 1, "2026-12-02", bonus=5)
    ca.apply_corporate_actions(conn, "2026-12-02")
    got = [r[0] for r in conn.execute("SELECT shares FROM portfolio_pending_orders ORDER BY id").fetchall()]
    assert got == [1500, 300, 200, None]
