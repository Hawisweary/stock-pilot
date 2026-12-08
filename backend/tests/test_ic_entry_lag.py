"""因子 IC 未来收益从次日收盘算起(config.IC_ENTRY_LAG=1);IC 分析缓存键带口径(临时库)"""
from __future__ import annotations

import sqlite3

import pytest

from services import ic_engine as ie

# 一只股票 5 个交易日的收盘:10, 11, 12.1, 12.1, 13.31
CLOSES = [("2026-01-05", 10.0), ("2026-01-06", 11.0), ("2026-01-07", 12.1), ("2026-01-08", 12.1), ("2026-01-09", 13.31)]


@pytest.fixture
def quotes_db(tmp_path, monkeypatch):
    db = str(tmp_path / "q.db")
    conn = sqlite3.connect(db)
    conn.executescript(
        """
        CREATE TABLE stocks (id INTEGER PRIMARY KEY, code TEXT, is_active INTEGER DEFAULT 1);
        CREATE TABLE stock_daily_quotes (stock_id INTEGER, trade_date TEXT, close REAL, volume REAL,
                                         adj_close REAL, is_suspended INTEGER DEFAULT 0);
        INSERT INTO stocks VALUES (1, '600001', 1);
        """
    )
    conn.executemany("INSERT INTO stock_daily_quotes VALUES (1, ?, ?, 1e6, ?, 0)", [(d, c, c) for d, c in CLOSES])
    conn.commit()
    conn.close()
    monkeypatch.setattr(ie, "DB_PATH", db)
    return db


def test_default_lag_is_one():
    import config

    assert config.IC_ENTRY_LAG == 1


def test_sqlite_forward_returns_lag(quotes_db):
    r0 = ie._sqlite_forward_returns(1, lag=0)["600001"]
    r1 = ie._sqlite_forward_returns(1, lag=1)["600001"]
    # lag=0(旧):01-05 收盘买、01-06 卖 = +10%
    assert r0["2026-01-05"] == pytest.approx(10.0)
    # lag=1(新):01-05 出信号,01-06 收盘买、01-07 卖 = +10%;01-07 出信号 → 01-08 买、01-09 卖 = +10%
    assert r1["2026-01-05"] == pytest.approx(10.0)
    assert r1["2026-01-06"] == pytest.approx(0.0)  # 01-07 买 12.1、01-08 卖 12.1
    assert r1["2026-01-07"] == pytest.approx(10.0)
    # 最后两天没有"次日买 + 持有 1 天"的完整窗口
    assert "2026-01-08" not in r1 and "2026-01-09" not in r1
    assert "2026-01-08" in r0


def test_default_loader_uses_config_lag(quotes_db, monkeypatch):
    seen = {}

    def fake(forward_days, lag):
        seen["lag"] = lag
        return {}

    monkeypatch.setattr(ie, "_sqlite_forward_returns", fake)
    monkeypatch.setattr("services.research_quotes.use_arctic", lambda: False)
    ie._load_price_forward_returns_uncached(5)
    assert seen["lag"] == 1


def test_cache_key_carries_ic_method(tmp_path, monkeypatch):
    import database
    from services import factor_analysis_cache as fac

    cache = str(tmp_path / "cache.db")
    conn = sqlite3.connect(cache)
    conn.execute(
        """CREATE TABLE factor_analysis_cache (factor_id TEXT, forward_days INTEGER, data_date TEXT,
           result_json TEXT, updated_at TEXT, PRIMARY KEY (factor_id, forward_days, data_date))"""
    )
    # 旧口径留下的缓存(键里没有口径)
    conn.execute("INSERT INTO factor_analysis_cache VALUES ('F001', 20, '2026-12-08', '{\"old\": 1}', '')")
    conn.commit()
    conn.close()
    monkeypatch.setattr(database, "cache_connect", lambda: sqlite3.connect(cache))

    assert fac.get_cached("F001", 20, "2026-12-08") is None  # 旧缓存不命中
    fac.store("F001", 20, "2026-12-08", {"new": 1})
    assert fac.get_cached("F001", 20, "2026-12-08") == {"new": 1}
    conn = sqlite3.connect(cache)
    keys = {r[0] for r in conn.execute("SELECT data_date FROM factor_analysis_cache")}
    conn.close()
    assert keys == {"2026-12-08", "2026-12-08|lag1"}
