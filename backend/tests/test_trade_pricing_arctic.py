"""D7 第 3 批 ④:补执行历史日期的单 / 历史涨跌停价改用 ArcticDB 原始价与 pre_close。临时 LMDB / SQLite。"""
from __future__ import annotations

import os
import sqlite3
import sys
from datetime import datetime

import pandas as pd
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

pytest.importorskip("arcticdb")

from services import arctic_store as st  # noqa: E402
from services import trade_pricing as tp  # noqa: E402


@pytest.fixture
def env(tmp_path, monkeypatch):
    import config

    uri = f"lmdb://{tmp_path / 'arctic'}?map_size=1GB"
    monkeypatch.setattr(config, "ARCTIC_URI", uri)
    lib = st.get_library(st.LIB_CN, uri=uri)
    rows = [  # 11-03 10 送 10 除权:原始开盘 10.1、前收(已调整)10.0
        {"ts_code": "000001.SZ", "trade_date": "20261102", "open": 19.8, "high": 20.2, "low": 19.6, "close": 20.0,
         "pre_close": 19.8, "change": 0, "pct_chg": 0, "vol": 1.0, "amount": 1.0},
        {"ts_code": "000001.SZ", "trade_date": "20261103", "open": 10.1, "high": 10.4, "low": 10.0, "close": 10.2,
         "pre_close": 10.0, "change": 0, "pct_chg": 0, "vol": 1.0, "amount": 1.0},
    ]
    st.write_days(st.DAILY, st.from_tushare_daily(pd.DataFrame(rows)), lib)
    c = sqlite3.connect(str(tmp_path / "t.db"))
    c.executescript("""CREATE TABLE stocks (id INTEGER PRIMARY KEY, code TEXT);
        CREATE TABLE stock_daily_quotes (stock_id INTEGER, trade_date TEXT, open REAL, close REAL);""")
    c.execute("INSERT INTO stocks VALUES (1, '000001')")
    c.executemany("INSERT INTO stock_daily_quotes VALUES (1,?,?,?)", [
        ("2026-11-02", 9.9, 10.0),            # 除权后被改写成前复权价
        ("2026-11-03", 10.1, 10.2),
        ("2026-12-07", 10.5, 10.6)])           # "今天":照旧读 SQLite
    monkeypatch.setattr(tp, "_now_cn", lambda: datetime(2026, 12, 7, 10, 0))
    yield c
    c.close()


def test_historical_prices_from_arctic(env):
    c = env
    assert tp._get_open_price(c, 1, "2026-11-02", strict=True) == (19.8, "2026-11-02")    # 原始价,不是 9.9
    assert tp._get_eod_close(c, 1, "2026-11-02") == (20.0, "2026-11-02")
    assert tp._db_prev_close(c, 1, "2026-11-03") == 10.0                                  # 除权日:调整后的前收
    assert tp._get_open_price(c, 1, "2026-12-07", strict=True) == (10.5, "2026-12-07")    # 今天:SQLite
    assert tp._get_open_price(c, 1, "2026-11-05", strict=True) is None                    # 两边都没有


def test_falls_back_when_arctic_missing(env, monkeypatch, tmp_path):
    import config

    monkeypatch.setattr(config, "ARCTIC_URI", f"lmdb://{tmp_path / 'none'}?map_size=64MB")
    assert tp._get_open_price(env, 1, "2026-11-02", strict=True) == (9.9, "2026-11-02")
