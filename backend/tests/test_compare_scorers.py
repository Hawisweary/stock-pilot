"""评分只读对比(scripts/compare_scorers.py)。不联网,临时 LMDB / 临时 SQLite;真实库只读。"""
from __future__ import annotations

import os
import sqlite3
import sys

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

pytest.importorskip("arcticdb")

import scripts.compare_scorers as cs  # noqa: E402
from services import arctic_store as st  # noqa: E402

DAYS = pd.bdate_range("2026-08-03", periods=70)
CODES = [f"{i:06d}" for i in range(1, 9)]


@pytest.fixture
def env(tmp_path):
    uri = f"lmdb://{tmp_path / 'arctic'}?map_size=1GB"
    lib = st.get_library(st.LIB_CN, uri=uri)
    rng = np.random.default_rng(5)
    daily, adj, basic, sq = [], [], [], []
    for j, code in enumerate(CODES):
        px = 10 * np.exp(np.cumsum(rng.normal(0, 0.01 * (j + 1), len(DAYS))))
        f = np.where(np.arange(len(DAYS)) >= 60, 2.0, 1.0) if j == 0 else np.ones(len(DAYS))   # 000001 第 60 天 10 送 10
        raw = px / f                              # 除权后原始价减半(前复权价连续)
        for i, d in enumerate(DAYS):
            td = d.strftime("%Y%m%d")
            daily.append({"ts_code": f"{code}.SZ", "trade_date": td, "open": raw[i], "high": raw[i] * 1.01,
                          "low": raw[i] * 0.99, "close": raw[i], "pre_close": raw[i], "change": 0.0,
                          "pct_chg": 0.0, "vol": 1000.0, "amount": raw[i] * 100.0})
            adj.append({"ts_code": f"{code}.SZ", "trade_date": td, "adj_factor": f[i]})
            basic.append({"ts_code": f"{code}.SZ", "trade_date": td, "turnover_rate": 1.0 + j})
            sq.append((j + 1, d.strftime("%Y-%m-%d"), raw[i], raw[i] * 1.01, raw[i] * 0.99, raw[i],
                       1000.0, raw[i] * 1e5, 0.0, 1.0 + j))
    for name, conv, rows in ((st.DAILY, st.from_tushare_daily, daily), (st.ADJ, st.from_tushare_adj, adj),
                             (st.BASIC, st.from_tushare_basic, basic)):
        st.write_days(name, conv(pd.DataFrame(rows)), lib)
    real = str(tmp_path / "afr.db")
    c = sqlite3.connect(real)
    c.executescript("""
        CREATE TABLE stocks (id INTEGER PRIMARY KEY, code TEXT, name TEXT, is_active INTEGER DEFAULT 1);
        CREATE TABLE stock_daily_quotes (stock_id INTEGER, trade_date TEXT, open REAL, high REAL, low REAL, close REAL,
                                         volume REAL, amount REAL, change_pct REAL, turnover REAL);
        CREATE TABLE comprehensive_scores (stock_id INTEGER, calc_date TEXT, max_drawdown_60d REAL, volatility_20d REAL);
    """)
    c.executemany("INSERT INTO stocks (id, code, name) VALUES (?,?,?)", [(j + 1, code, code) for j, code in enumerate(CODES)])
    c.executemany("INSERT INTO stock_daily_quotes VALUES (?,?,?,?,?,?,?,?,?,?)", sq)   # SQLite 存原始价(除权处跳空)
    c.commit()
    c.close()
    return lib, real


def test_compare_scorers_runs_and_flags_ex_rights(env):
    lib, real = env
    before = os.path.getmtime(real)
    r = cs.run(DAYS[-1].strftime("%Y-%m-%d"), days=200, real=real, lib=lib, probes=["risk_score", "sentiment"])
    assert os.path.getmtime(real) == before                                     # 真实库没被写
    assert r["rows"] == {"sqlite": 70 * 8, "arctic": 70 * 8}
    risk = r["probes"]["risk_score"]["value"]
    assert risk["both"] == 8
    assert risk["worst"][0][0] == "000001"                                      # 除权跳空只在 SQLite 那边
    sen = r["probes"]["sentiment"]["value"]
    assert sen["both"] == 8 and sen["corr"] is not None
