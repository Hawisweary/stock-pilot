"""页面 K 线改读 ArcticDB(services/display_quotes,D7 第 3 批 ①)。不联网,临时 LMDB / SQLite。"""
from __future__ import annotations

import asyncio
import os
import sqlite3
import sys

import pandas as pd
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

pytest.importorskip("arcticdb")

from services import arctic_store as st  # noqa: E402
from services import display_quotes as dq  # noqa: E402

DAYS = pd.bdate_range("2026-11-02", periods=10)


@pytest.fixture
def env(tmp_path, monkeypatch):
    uri = f"lmdb://{tmp_path / 'arctic'}?map_size=1GB"
    lib = st.get_library(st.LIB_CN, uri=uri)
    daily, adj = [], []
    for i, d in enumerate(DAYS):
        raw = 20.0 if i < 5 else 10.0                                       # 第 6 天 10 送 10 除权
        daily.append({"ts_code": "000001.SZ", "trade_date": d.strftime("%Y%m%d"), "open": raw, "high": raw,
                      "low": raw, "close": raw, "pre_close": raw, "change": 0.0, "pct_chg": 0.0,
                      "vol": 10.0, "amount": 1.0})
        adj.append({"ts_code": "000001.SZ", "trade_date": d.strftime("%Y%m%d"), "adj_factor": 1.0 if i < 5 else 2.0})
    st.write_days(st.DAILY, st.from_tushare_daily(pd.DataFrame(daily)), lib)
    st.write_days(st.ADJ, st.from_tushare_adj(pd.DataFrame(adj)), lib)
    db = str(tmp_path / "afr.db")
    c = sqlite3.connect(db)
    c.executescript("""CREATE TABLE stocks (id INTEGER PRIMARY KEY, code TEXT);
        CREATE TABLE stock_daily_quotes (stock_id INTEGER, trade_date TEXT, open REAL, high REAL, low REAL,
                                         close REAL, volume REAL);""")
    c.execute("INSERT INTO stocks VALUES (7, '000001')")
    c.executemany("INSERT INTO stock_daily_quotes VALUES (7,?,?,?,?,?,?)", [
        ("2026-11-02", 10, 10, 10, 10, 0.1),                               # SQLite 被改写成前复权、量按手
        ("2026-11-16", 10.5, 10.6, 10.4, 10.5, 1200.0),                    # ArcticDB 还没有的一天 → 补
        ("2026-11-17", None, None, None, None, None)])
    c.commit()
    c.close()
    monkeypatch.setattr(st, "get_library", lambda *a, **k: lib)
    import config
    monkeypatch.setattr(config, "DB_PATH", db)
    return lib, db


def test_daily_bars_adjust_and_fill(env):
    lib, db = env
    q = dq.daily_bars(7, adjust="qfq", db_path=db, lib=lib)
    assert [b["trade_date"] for b in q][-2:] == ["2026-11-13", "2026-11-16"] and len(q) == 11
    assert q[0]["close"] == 10.0 and q[5]["close"] == 10.0                  # 前复权:除权前后连续
    assert q[0]["volume"] == 1000.0                                          # 量按股
    assert q[-1] == {"trade_date": "2026-11-16", "open": 10.5, "high": 10.6, "low": 10.4, "close": 10.5,
                     "volume": 1200.0}
    raw = dq.daily_bars(7, adjust="none", db_path=db, lib=lib)
    assert raw[0]["close"] == 20.0 and raw[5]["close"] == 10.0
    h = dq.daily_bars(7, adjust="hfq", db_path=db, lib=lib)
    assert h[5]["close"] == 20.0 and h[-1]["close"] == 21.0                  # 补的天也换成后复权
    assert dq.daily_bars(99, db_path=db, lib=lib) == []


def test_kline_endpoints_switch(env, monkeypatch):
    from api import realtime, stocks

    monkeypatch.setattr(stocks, "DB_PATH", env[1])
    monkeypatch.setattr(realtime, "DB_PATH", env[1])
    old = asyncio.run(stocks.stock_kline(7, period="daily", days=60))
    assert [b["close"] for b in old["kline"]] == [10, 10.5]                 # 默认照旧读 SQLite
    monkeypatch.setenv("AFR_DISPLAY_ENGINE", "arctic")
    new = asyncio.run(stocks.stock_kline(7, period="daily", days=60))
    assert len(new["kline"]) == 11 and new["kline"][0]["close"] == 10.0 and "technical" in new
    w = asyncio.run(stocks.stock_kline(7, period="weekly", days=60))
    assert len(w["kline"]) == 3
    r = asyncio.run(realtime.get_realtime_kline(7, period="daily"))
    assert r["kline"][0]["date"] == "2026-11-02" and r["kline"][-1]["close"] == 10.5
