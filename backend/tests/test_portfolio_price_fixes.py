"""模拟盘取价的 4 处修复(2026-12-03 第 3 批摸底发现):昨收、未实现盈亏口径、空收盘价、海龟止损除权换算。
不联网,临时 SQLite。"""
from __future__ import annotations

import os
import sqlite3
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from services import portfolio_performance as pperf  # noqa: E402
from services import portfolio_svc as svc  # noqa: E402


@pytest.fixture
def conn(tmp_path):
    c = sqlite3.connect(str(tmp_path / "t.db"))
    c.executescript("""
        CREATE TABLE stocks (id INTEGER PRIMARY KEY, code TEXT, name TEXT);
        CREATE TABLE stock_daily_quotes (stock_id INTEGER, trade_date TEXT, open REAL, close REAL, adj_close REAL,
                                         high REAL, low REAL);
        CREATE TABLE stock_ex_rights (stock_id INTEGER, ex_date TEXT, cash_div REAL, bonus_ratio REAL,
                                      transfer_ratio REAL);
        CREATE TABLE trade_journal (id INTEGER PRIMARY KEY, portfolio_id INTEGER, stock_id INTEGER,
                                    trade_date TEXT, action TEXT);
    """)
    c.executemany("INSERT INTO stocks VALUES (?,?,?)", [(1, "000001", "A"), (2, "000002", "B")])
    # 股票 1:12-01 20、12-02 10 送 10 除权后 10.2、12-03 10.5;adj_close 是被改写过的复权价
    c.executemany("INSERT INTO stock_daily_quotes VALUES (?,?,?,?,?,?,?)", [
        (1, "2026-11-28", 19.5, 19.8, 9.9, 20, 19), (1, "2026-12-01", 19.8, 20.0, 10.0, 20.2, 19.6),
        (1, "2026-12-02", 10.1, 10.2, 10.2, 10.4, 10.0), (1, "2026-12-03", 10.2, 10.5, 10.5, 10.6, 10.1),
        (2, "2026-12-02", 5.0, 5.0, 5.0, 5.1, 4.9), (2, "2026-12-03", None, None, None, None, None),  # 残行
    ])
    c.execute("INSERT INTO stock_ex_rights VALUES (1, '2026-12-02', 0, 10, 0)")   # 每 10 股送 10 股
    c.execute("INSERT INTO trade_journal (portfolio_id, stock_id, trade_date, action) VALUES (7, 1, '2026-11-28', 'BUY')")
    c.commit()
    return c


def test_prev_close_is_last_before_effective_trade_date(conn):
    # 盘中:有效交易日 12-04,库里只到 12-03 → 昨收应是 12-03(以前取倒数第二条 = 12-02)
    assert svc._fetch_prev_closes(conn, [1], "2026-12-04") == {1: 10.5}
    # 收盘后:库里已有 12-03,有效交易日 12-03 → 昨收 12-02
    assert svc._fetch_prev_closes(conn, [1], "2026-12-03") == {1: 10.2}
    assert svc._fetch_prev_closes(conn, [], "2026-12-03") == {}


def test_unrealized_uses_raw_close(conn):
    conn.execute("UPDATE stock_daily_quotes SET adj_close = 99 WHERE stock_id=1 AND trade_date='2026-12-03'")
    assert pperf._latest_close(conn, 1) == 10.5          # 不是被改写的 adj_close


def test_latest_close_row_skips_null(conn):
    assert svc._latest_close_row(conn, "000002") == (5.0,)


def test_turtle_stop_adjusted_for_bonus_shares(conn):
    m = svc._ex_rights_multiplier(conn, 1, "2026-11-28", "2026-12-03")
    assert m == pytest.approx(0.5)
    stop = svc._turtle_stop_on(conn, 7, 1, 18.0, "2026-12-03")
    assert stop == pytest.approx(9.0)
    series = {"2026-12-02": {"close": 10.2, "low": 10.0}, "2026-12-03": {"close": 10.5, "low": 10.1}}
    dates = ["2026-12-02", "2026-12-03"]
    assert svc._turtle_exit_reason(series, dates, exit_period=10, stop_price=18.0) == "stop"   # 旧口径:误触发
    assert svc._turtle_exit_reason(series, dates, exit_period=10, stop_price=stop) is None      # 换算后:不触发
    assert svc._turtle_exit_reason(series, dates, exit_period=10, stop_price=svc._turtle_stop_on(
        conn, 7, 1, 21.2, "2026-12-03")) == "stop"                                               # 真跌破照样止损


def test_turtle_stop_cash_dividend_and_no_events(conn):
    conn.execute("INSERT INTO stock_ex_rights VALUES (1, '2026-12-03', 0.5, 0, 0)")         # 每股派 0.5,除权前 10.2
    m = svc._ex_rights_multiplier(conn, 1, "2026-12-02", "2026-12-03")
    assert m == pytest.approx((10.2 - 0.5) / 10.2)
    assert svc._ex_rights_multiplier(conn, 1, "2026-12-03", "2026-12-03") == 1.0
    assert svc._turtle_stop_on(conn, 7, 2, 4.0, "2026-12-03") == 4.0                         # 没买入记录 → 原样
    assert svc._turtle_stop_on(conn, 7, 1, None, "2026-12-03") is None
