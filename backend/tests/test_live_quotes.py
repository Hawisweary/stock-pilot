"""线上评分 / 信号取日线(services/live_quotes,AFR_LIVE_ENGINE=arctic)。临时 LMDB / SQLite。"""
from __future__ import annotations

import os
import sqlite3
import sys

import pandas as pd
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

pytest.importorskip("arcticdb")

from services import arctic_store as st  # noqa: E402
from services import live_quotes as lq  # noqa: E402

DAYS = pd.bdate_range("2026-11-02", periods=8)


@pytest.fixture
def env(tmp_path, monkeypatch):
    import config

    uri = f"lmdb://{tmp_path / 'arctic'}?map_size=1GB"
    monkeypatch.setattr(config, "ARCTIC_URI", uri)
    lib = st.get_library(st.LIB_CN, uri=uri)
    daily, adj, basic = [], [], []
    for i, d in enumerate(DAYS):
        raw = 20.0 if i < 4 else 10.0                                    # 第 5 天 10 送 10
        td = d.strftime("%Y%m%d")
        daily.append({"ts_code": "000001.SZ", "trade_date": td, "open": raw, "high": raw * 1.02, "low": raw * 0.98,
                      "close": raw, "pre_close": raw, "change": 0, "pct_chg": 0, "vol": 10.0, "amount": 5.0})
        adj.append({"ts_code": "000001.SZ", "trade_date": td, "adj_factor": 1.0 if i < 4 else 2.0})
        basic.append({"ts_code": "000001.SZ", "trade_date": td, "turnover_rate": 1.5})
    st.write_days(st.DAILY, st.from_tushare_daily(pd.DataFrame(daily)), lib)
    st.write_days(st.ADJ, st.from_tushare_adj(pd.DataFrame(adj)), lib)
    st.write_days(st.BASIC, st.from_tushare_basic(pd.DataFrame(basic)), lib)
    db = str(tmp_path / "afr.db")
    c = sqlite3.connect(db)
    c.executescript("""CREATE TABLE stocks (id INTEGER PRIMARY KEY, code TEXT, name TEXT, is_active INTEGER DEFAULT 1);
        CREATE TABLE stock_daily_quotes (stock_id INTEGER, trade_date TEXT, open REAL, high REAL, low REAL, close REAL,
                                         volume REAL, amount REAL, turnover REAL);""")
    c.execute("INSERT INTO stocks (id, code, name) VALUES (7, '000001', 'A')")
    c.executemany("INSERT INTO stock_daily_quotes VALUES (7,?,?,?,?,?,?,?,?)", [
        ("2026-11-02", 9, 9, 9, 9, 0.1, 1, 1),                           # SQLite 改写过的旧行:不用
        ("2026-11-12", 10.4, 10.6, 10.2, 10.5, 1200, 12600, 2.0)])       # ArcticDB 还没有的一天:补上
    c.commit()
    c.close()
    monkeypatch.setattr(config, "DB_PATH", db)
    lq.clear_cache()
    yield lib, db
    lq.clear_cache()


def test_rows_desc_qfq_fill_and_before(env):
    lib, db = env
    r = lq.rows(7, 3, ("trade_date", "close", "volume"))
    assert r == [("2026-11-12", 10.5, 1200.0), ("2026-11-11", 10.0, 1000.0), ("2026-11-10", 10.0, 1000.0)]
    allr = lq.rows(7, 100, ("trade_date", "close"))
    assert len(allr) == 9 and allr[-1] == ("2026-11-02", 10.0)           # 前复权:除权前 20 → 10,连续
    b = lq.rows(7, 2, ("trade_date", "close", "turnover"), before="2026-11-05", as_dict=True)
    assert b == [{"trade_date": "2026-11-05", "close": 10.0, "turnover": 1.5},
                 {"trade_date": "2026-11-04", "close": 10.0, "turnover": 1.5}]
    assert lq.rows(99, 5) == []


def test_switch_in_consumers(env, monkeypatch):
    lib, db = env
    from services import risk_scorer as rs
    from services import strategy_selector as ss

    monkeypatch.setattr(rs, "DB_PATH", db)
    monkeypatch.setenv("AFR_LIVE_ENGINE", "arctic")
    c = sqlite3.connect(db)
    turtle_rows = []
    monkeypatch.setattr(ss, "turtle_score", lambda series, dates, i, entry=20: turtle_rows.append(dates) or 50.0)
    ss._turtle_live_score(c, 7, entry=5)
    assert turtle_rows[0][-1] == "2026-11-12" and len(turtle_rows[0]) == 7
    monkeypatch.setenv("AFR_LIVE_ENGINE", "sqlite")
    turtle_rows.clear()
    assert ss._turtle_live_score(c, 7, entry=5) is None                  # SQLite 只有 2 行,不够
    c.close()


def test_shadow_temp_table(env, monkeypatch):
    lib, db = env
    c = sqlite3.connect(db)
    assert lq.install_shadow(c) is False                                 # 开关关着:不装
    monkeypatch.setenv("AFR_LIVE_ENGINE", "arctic")
    assert lq.install_shadow(c, days=400) is True
    got = c.execute("SELECT trade_date, close, volume FROM stock_daily_quotes WHERE stock_id=7 ORDER BY trade_date").fetchall()
    assert got[0] == ("2026-11-02", 10.0, 1000.0) and got[-1] == ("2026-11-12", 10.5, 1200.0) and len(got) == 9
    lq.drop_shadow(c)
    assert c.execute("SELECT COUNT(*) FROM stock_daily_quotes").fetchone()[0] == 2   # 去掉后又是原表
    c.close()


def test_fill_day_exrights_rebases_earlier_prices(env):
    """ArcticDB 停在 11/11(收 10),SQLite 补 11/12:10 送 10 除权,收 5.25、涨 5% → 交易所昨收 5.0。
    前面的价格要按 0.5 换算,不能出现 10 → 5.25 的假跌;11/13 没除权,不再换算。"""
    lib, db = env
    c = sqlite3.connect(db)
    c.execute("ALTER TABLE stock_daily_quotes ADD COLUMN change_pct REAL")
    c.execute("DELETE FROM stock_daily_quotes WHERE trade_date='2026-11-12'")
    c.executemany("INSERT INTO stock_daily_quotes VALUES (7,?,?,?,?,?,?,?,?,?)", [
        ("2026-11-12", 5.1, 5.3, 5.0, 5.25, 2000, 10500, 2.0, 5.0),
        ("2026-11-13", 5.3, 5.6, 5.2, 5.5, 2100, 11500, 2.1, 4.76)])
    c.commit()
    c.close()
    lq.clear_cache()
    r = lq.rows(7, 4, ("trade_date", "close"))
    assert r[0] == ("2026-11-13", 5.5) and r[1] == ("2026-11-12", 5.25)
    assert r[2] == ("2026-11-11", 5.0) and r[3] == ("2026-11-10", 5.0)
    assert lq.rows(7, 100, ("trade_date", "close"))[-1] == ("2026-11-02", 5.0)


def test_exrights_ratio_threshold():
    assert lq._exrights_ratio(10.05, 0.5, 10.0) is None          # 昨收 10.0 = 前收
    assert lq._exrights_ratio(5.25, 5.0, 10.0) == pytest.approx(0.5)
    assert lq._exrights_ratio(10.0, None, 10.0) is None
    assert lq._exrights_ratio(10.0, 1.0, 0) is None
