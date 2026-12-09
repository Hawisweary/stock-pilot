"""每日 / 夜间估值快照补拉:明确拉库里最新完整交易日那天(12/9 主机补拉后仍 0 行)。"""
import sqlite3
import subprocess

import config
import db_util
from services import scheduler


def _db(n):
    c = sqlite3.connect(":memory:")
    c.execute("CREATE TABLE valuation_snapshots (stock_id INT, as_of_date TEXT)")
    c.executemany("INSERT INTO valuation_snapshots VALUES (?, '2026-12-09')", [(i,) for i in range(n)])
    return c


def test_retry_passes_explicit_day(monkeypatch):
    monkeypatch.setattr(config, "latest_trading_date", lambda *a, **k: "2026-12-09")
    monkeypatch.setattr(db_util, "connect_db", lambda **k: _db(0))
    seen = {}

    def fake_run(cmd, **k):
        seen["cmd"] = cmd
        return subprocess.CompletedProcess(cmd, 0, stdout="{'valuation': {'rows': 5290}}\n", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    assert scheduler._valuation_snapshot_retry() == "2026-12-09 原 0 行 → 5290 行"
    i = seen["cmd"].index("--valuation-date")
    assert seen["cmd"][i + 1] == "2026-12-09"


def test_retry_skips_when_full(monkeypatch):
    monkeypatch.setattr(config, "latest_trading_date", lambda *a, **k: "2026-12-09")
    monkeypatch.setattr(db_util, "connect_db", lambda **k: _db(1200))
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(AssertionError("不该补拉")))
    assert scheduler._valuation_snapshot_retry() == ""
