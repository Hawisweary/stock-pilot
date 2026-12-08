"""scripts/valuation_gap_fill.py:估值快照补缺(临时库,Tushare 打桩)"""
from __future__ import annotations

import importlib.util
import sqlite3
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "valuation_gap_fill.py"
DATES = ["2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04", "2026-12-07", "2026-12-08"]


def _load():
    spec = importlib.util.spec_from_file_location("vgf_script", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def env(tmp_path, monkeypatch):
    db = str(tmp_path / "v.db")
    conn = sqlite3.connect(db)
    conn.executescript(
        """
        CREATE TABLE stocks (id INTEGER PRIMARY KEY, code TEXT, market TEXT, is_active INTEGER);
        CREATE TABLE stock_daily_quotes (stock_id INTEGER, trade_date TEXT, close REAL);
        CREATE TABLE valuation_snapshots (
            id INTEGER PRIMARY KEY AUTOINCREMENT, stock_id INTEGER NOT NULL, as_of_date TEXT NOT NULL,
            pe_ttm REAL, pb REAL, market_cap REAL, dividend_yield REAL, source TEXT DEFAULT 'tencent',
            peg_ratio REAL, ps_ratio REAL, pe REAL, turnover_rate REAL, turnover_rate_f REAL,
            volume_ratio REAL, dividend_yield_ttm REAL, total_share REAL, float_share REAL,
            free_share REAL, limit_status INTEGER, UNIQUE(stock_id, as_of_date));
        """
    )
    conn.executemany("INSERT INTO stocks VALUES (?, ?, 'A', 1)", [(1, "600001"), (2, "000002"), (3, "600003")])
    for d in DATES:
        conn.executemany("INSERT INTO stock_daily_quotes VALUES (?, ?, 10)", [(i, d) for i in (1, 2, 3)])
    # 周六只有 1 行行情:不算交易日
    conn.execute("INSERT INTO stock_daily_quotes VALUES (1, '2026-12-05', 10)")
    # 12-01~12-04 快照完整;12-07 只有 1 行(带别处写的 peg_ratio);12-08 没有
    for d in DATES[:4]:
        conn.executemany("INSERT INTO valuation_snapshots (stock_id, as_of_date, pe_ttm) VALUES (?, ?, 9)",
                         [(i, d) for i in (1, 2, 3)])
    conn.execute("INSERT INTO valuation_snapshots (stock_id, as_of_date, pe_ttm, peg_ratio) VALUES (1, '2026-12-07', 1, 0.8)")
    conn.commit()
    conn.close()

    mod = _load()
    calls: list[str] = []

    def fake_fetch(trade_date):
        calls.append(trade_date)
        return {
            "600001.SH": {"pe_ttm": 20.0, "pb": 2.0, "ps_ttm": 3.0, "market_cap": 100.0, "limit_status": 0},
            "000002.SZ": {"pe_ttm": 30.0, "pb": 3.0, "ps_ttm": 4.0},
            "600003.SH": {"pe_ttm": 40.0},
            "999999.SH": {"pe_ttm": 1.0},  # 不在股票表里:跳过
        }

    import services.tushare_adapter as ta

    monkeypatch.setattr(ta, "fetch_market_daily_basic", fake_fetch)
    return mod, db, calls


def _argv(monkeypatch, *a):
    monkeypatch.setattr(sys, "argv", ["x", *a])


def test_find_gaps_skips_non_trading_days(env):
    mod, db, _ = env
    conn = sqlite3.connect(db)
    gaps = mod.find_gaps(conn, days=60, min_rows=3, min_quote_rows=3)
    conn.close()
    assert gaps == [{"date": "2026-12-07", "rows": 1}, {"date": "2026-12-08", "rows": 0}]


def test_dry_run_no_network_no_write(env, monkeypatch, capsys):
    mod, db, calls = env
    _argv(monkeypatch, "--dry-run", "--db", db, "--min-rows", "3", "--min-quote-rows", "3")
    mod.main()
    assert calls == []
    conn = sqlite3.connect(db)
    assert conn.execute("SELECT COUNT(*) FROM valuation_snapshots").fetchone()[0] == 13
    conn.close()
    assert "2026-12-08" in capsys.readouterr().out


def test_fill_upserts_and_keeps_other_columns(env, monkeypatch):
    mod, db, calls = env
    _argv(monkeypatch, "--db", db, "--min-rows", "3", "--min-quote-rows", "3")
    mod.main()
    assert calls == ["20261208", "20261207"]
    conn = sqlite3.connect(db)
    for d in ("2026-12-07", "2026-12-08"):
        assert conn.execute("SELECT COUNT(*) FROM valuation_snapshots WHERE as_of_date=?", (d,)).fetchone()[0] == 3
    r = conn.execute(
        "SELECT pe_ttm, pb, ps_ratio, market_cap, source, peg_ratio, limit_status FROM valuation_snapshots"
        " WHERE stock_id=1 AND as_of_date='2026-12-07'"
    ).fetchone()
    # Tushare 的列更新了;别处写的 peg_ratio 保留
    assert r == (20.0, 2.0, 3.0, 100.0, "tushare", 0.8, 0)
    # 完整的日子没动
    assert conn.execute("SELECT COUNT(*) FROM valuation_snapshots WHERE pe_ttm=9").fetchone()[0] == 12
    conn.close()


def test_max_fill_caps_requests(env, monkeypatch):
    mod, db, calls = env
    _argv(monkeypatch, "--db", db, "--min-rows", "3", "--min-quote-rows", "3", "--max-fill", "1")
    mod.main()
    assert calls == ["20261208"]  # 最近的优先,只补 1 天
