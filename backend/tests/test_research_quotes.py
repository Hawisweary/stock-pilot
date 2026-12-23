"""D7 读取方迁移第 1 批(研究层):AFR_RESEARCH_ENGINE=arctic 时回测 / IC / 机器学习从 ArcticDB 取日线。
两边数据等价时结果相同;有拆股时 ArcticDB 分支给前复权价。不联网,临时 SQLite + 临时 LMDB。"""
from __future__ import annotations

import os
import sqlite3
import sys

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

pytest.importorskip("arcticdb")

import config  # noqa: E402
from services import arctic_store as st  # noqa: E402
from services import research_quotes as rq  # noqa: E402

DAYS = [d.strftime("%Y-%m-%d") for d in pd.bdate_range("2026-06-01", periods=40)]
STOCKS = [(1, "000001", "平安银行", 1), (2, "600519", "贵州茅台", 1), (3, "300750", "宁德时代", 0)]


def _px(sid, i):
    return round(10.0 * sid + i * 0.1 + (sid * 0.37 * i) % 1.3, 2)


@pytest.fixture
def env(tmp_path, monkeypatch):
    db = str(tmp_path / "afr.db")
    conn = sqlite3.connect(db)
    conn.executescript("""
        CREATE TABLE stocks (id INTEGER PRIMARY KEY, code TEXT, name TEXT, is_active INTEGER, industry_sw TEXT);
        CREATE TABLE stock_daily_quotes (stock_id INTEGER, trade_date TEXT, open REAL, high REAL, low REAL,
            close REAL, adj_close REAL, volume REAL, amount REAL, change_pct REAL, turnover REAL, is_suspended INTEGER);
    """)
    conn.executemany("INSERT INTO stocks VALUES (?,?,?,?, '银行')", STOCKS)
    raw = []
    for sid, code, _, _ in STOCKS:
        for i, d in enumerate(DAYS):
            c = _px(sid, i)
            raw.append((sid, d, c, c * 1.01, c * 0.99, c, c, 1000.0 * sid, 1e6 * sid, 1.0, 2.5, 0))
    conn.executemany("INSERT INTO stock_daily_quotes VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", raw)
    conn.commit()
    conn.close()

    uri = f"lmdb://{tmp_path / 'arctic'}?map_size=1GB"
    monkeypatch.setattr(config, "ARCTIC_URI", uri)
    monkeypatch.setattr(config, "DB_PATH", db)
    for mod in ("services.ic_engine", "services.backtest_engine", "services.backtest_vector", "services.price_backtest"):
        m = __import__(mod, fromlist=["x"])
        monkeypatch.setattr(m, "DB_PATH", db, raising=False)
    lib = st.get_library(st.LIB_CN, uri=uri)
    ts = {"000001": "000001.SZ", "600519": "600519.SH", "300750": "300750.SZ"}
    daily, adj, basic = [], [], []
    for sid, code, _, _ in STOCKS:
        for i, d in enumerate(DAYS):
            c, td = _px(sid, i), d.replace("-", "")
            daily.append({"ts_code": ts[code], "trade_date": td, "open": c, "high": c * 1.01, "low": c * 0.99,
                          "close": c, "pre_close": c, "change": 0.0, "pct_chg": 1.0,
                          "vol": 10.0 * sid, "amount": 1e3 * sid})       # 手 / 千元 → 1000 股 × sid、1e6 元 × sid
            adj.append({"ts_code": ts[code], "trade_date": td, "adj_factor": 1.0})
            basic.append({"ts_code": ts[code], "trade_date": td, "turnover_rate": 2.5})
    for name, conv, rows in ((st.DAILY, st.from_tushare_daily, daily), (st.ADJ, st.from_tushare_adj, adj),
                             (st.BASIC, st.from_tushare_basic, basic)):
        st.write_days(name, conv(pd.DataFrame(rows)), lib)
    return db, lib


def _both(monkeypatch, fn):
    monkeypatch.setenv("AFR_RESEARCH_ENGINE", "sqlite")
    a = fn()
    monkeypatch.setenv("AFR_RESEARCH_ENGINE", "arctic")
    b = fn()
    return a, b


def test_forward_returns_same(env, monkeypatch):
    from services import ic_engine as ie

    a, b = _both(monkeypatch, lambda: ie._load_price_forward_returns_uncached(5))
    assert set(a) == set(b) == {"000001", "600519", "300750"}           # IC 的股票池不看 is_active
    assert all(a[c] == b[c] for c in a)


def test_ml_panel_same(env, monkeypatch):
    from services.ml_quotes import load_quote_panel

    db, _ = env
    a, b = _both(monkeypatch, lambda: load_quote_panel(db))
    assert a[1] == b[1] == {"000001": 1, "600519": 2}                   # 只有 is_active=1
    assert a[2] == b[2]
    for c in a[0]:
        assert np.allclose(np.array([r[1:] for r in a[0][c]]), np.array([r[1:] for r in b[0][c]]))
        assert [r[0] for r in a[0][c]] == [r[0] for r in b[0][c]]


def test_close_volume_rows_and_dates(env, monkeypatch):
    rows = rq.arctic_close_volume_rows(DAYS[0], DAYS[-1])
    assert {r[0] for r in rows} == {"000001", "600519"} and len(rows) == 2 * len(DAYS)
    assert rows[0] == ("000001", DAYS[0], _px(1, 0), 1000.0)
    assert rq.arctic_trade_dates(DAYS[5], DAYS[9]) == DAYS[5:10]


def test_backtest_quote_map(env, monkeypatch):
    from services.backtest_engine import _arctic_backtest_quotes

    q = _arctic_backtest_quotes(DAYS[0], DAYS[-1])
    e = q["600519"][DAYS[3]]
    assert e["close"] == pytest.approx(_px(2, 3)) and e["volume"] == 2000.0 and e["is_suspended"] == 0
    assert set(e) == {"close", "volume", "amount", "open", "high", "low", "change_pct", "is_suspended",
                      "adj_ratio"}  # amount:P18 成交额(元)


def test_split_gives_continuous_qfq(env, monkeypatch):
    """拆股:原始价腰斩、因子翻倍 → 前复权价连续,收益正常。"""
    _, lib = env
    d = DAYS[20].replace("-", "")
    st.write_days(st.DAILY, st.from_tushare_daily(pd.DataFrame([{
        "ts_code": "000001.SZ", "trade_date": d, "open": 5.0, "high": 5.0, "low": 5.0, "close": _px(1, 20) / 2,
        "pre_close": 5.0, "change": 0.0, "pct_chg": 0.0, "vol": 20.0, "amount": 1e3}])), lib)
    adj = st.read_panel(st.ADJ, lib=lib)
    m = (adj.index.get_level_values("ts_code") == "000001.SZ") & (adj.index.get_level_values(0) >= pd.Timestamp(d))
    adj.loc[m, "adj_factor"] = 2.0
    lib.write(st.ADJ, adj)
    # 只改了这一天的原始价,之后几天原始价没变 → 这里只看拆股当天:前复权 = 原始 × 2 / 2 = 原始
    df = rq.arctic_quotes(DAYS[19], DAYS[21], columns=("close",), codes=["000001"])
    assert df["close"].tolist() == pytest.approx([_px(1, 19) / 2, _px(1, 20) / 2, _px(1, 21)])


def test_bad_column():
    with pytest.raises(ValueError):
        rq.arctic_quotes(columns=("nope",), codes=["000001"])
