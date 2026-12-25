"""D5:组合的"市场"字段 —— 旧库补列、只读时不改表、非 A 股账户进不了 A 股流程。"""
import os
import sqlite3
import sys

import pytest

sys.path.insert(0, os.path.dirname(__file__))
from test_portfolio_svc import patch_db, svc  # noqa: E402,F401


def _exec(sql, *args):
    import config

    with sqlite3.connect(config.DB_PATH) as c:
        return c.execute(sql, args).fetchall()


def test_new_portfolio_is_cn(svc):  # noqa: F811
    p = svc.create_portfolio("a")
    assert (p["market"], p["currency"]) == ("cn_a", "CNY")
    assert svc.get_portfolio(p["id"])["market"] == "cn_a" and svc.get_portfolios({})[0]["currency"] == "CNY"


def test_closed_and_unknown_markets(svc):  # noqa: F811
    assert "还没开放" in svc.create_portfolio("a", market="us")["error"]
    assert "没有这个市场" in svc.create_portfolio("a", market="hk")["error"]
    assert not _exec("SELECT * FROM portfolios")


def test_old_db_read_only_then_upgraded(svc, monkeypatch):  # noqa: F811
    monkeypatch.setattr("services.data_sources.tencent_quote", lambda codes: {})
    pid = svc.create_portfolio("a")["id"]
    svc.trade(pid, "000001", "buy", 100)
    _exec("ALTER TABLE portfolios DROP COLUMN market")
    got = svc.get_portfolios({})                                      # 只读:不改表,也不报错
    assert got[0]["market"] == "cn_a" and got[0]["total_value"] > 0
    assert "market" not in [r[1] for r in _exec("PRAGMA table_info(portfolios)")]
    svc.get_portfolio(pid)                                            # 写连接:补上,旧组合算 A 股
    assert _exec("SELECT market FROM portfolios") == [("cn_a",)]


def test_other_market_cannot_use_cn_flow(svc):  # noqa: F811
    pid = svc.create_portfolio("a")["id"]
    _exec("UPDATE portfolios SET market='us', rebalance_schedule='weekly' WHERE id=?", pid)
    assert "美股账户" in svc.trade(pid, "000001", "buy", 100)["error"]
    assert "美股账户" in svc.build_from_top_n(pid)["error"]
    svc.queue_scheduled_rebalances()
    assert not _exec("SELECT * FROM portfolio_pending_orders") and not _exec("SELECT * FROM trade_journal")


def test_market_cannot_be_changed(svc):  # noqa: F811
    pid = svc.create_portfolio("a")["id"]
    assert svc.update_portfolio_settings(pid, market="us")["market"] == "cn_a"


@pytest.mark.parametrize("already", [False, True])
def test_migration_66(tmp_path, already):
    from migrations import MIGRATIONS, run_migrations

    c = sqlite3.connect(tmp_path / "m.db")
    c.executescript(f"""CREATE TABLE portfolios (id INTEGER PRIMARY KEY, name TEXT{", market TEXT NOT NULL DEFAULT 'cn_a'" if already else ""});
        INSERT INTO portfolios (id, name) VALUES (5, 'x');
        CREATE TABLE industry_aliases (raw_name TEXT PRIMARY KEY, industry_sw TEXT NOT NULL);
        CREATE TABLE schema_version (id INTEGER PRIMARY KEY, version INTEGER NOT NULL DEFAULT 1, updated_at TEXT);
        INSERT INTO schema_version VALUES (1, 65, '');""")
    assert run_migrations(c) == MIGRATIONS[-1][0] >= 66
    assert c.execute("SELECT id, market FROM portfolios").fetchall() == [(5, "cn_a")]
