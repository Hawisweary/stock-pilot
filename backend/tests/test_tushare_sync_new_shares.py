"""新股发现:只收已上市(上市日不晚于今天)、库里没有的;--dry-run 不写库。"""
import sqlite3
from datetime import date

import scripts.tushare_sync_new_shares as m


def _conn():
    c = sqlite3.connect(":memory:")
    c.execute("CREATE TABLE stocks (id INTEGER PRIMARY KEY, code TEXT, name TEXT, market TEXT, list_date TEXT, updated_at TEXT)")
    c.execute("INSERT INTO stocks (code, name, market) VALUES ('600001', '老股', 'SH')")
    return c


ROWS = [
    {"ts_code": "600001.SH", "name": "老股", "issue_date": "2026-11-20"},
    {"ts_code": "301999.SZ", "name": "新股甲", "issue_date": "2026-12-08"},
    {"ts_code": "688999.SH", "name": "排期未上市", "issue_date": "2026-12-15"},
    {"ts_code": "920999.BJ", "name": "还没上市日", "issue_date": None},
]


def test_dry_run_only_listed_and_new(monkeypatch):
    monkeypatch.setattr(m, "fetch_new_share", lambda **k: ROWS)
    called = []
    monkeypatch.setattr(m, "register_stock", lambda *a, **k: called.append(a) or {})
    monkeypatch.setattr(m, "run_onboard_job", lambda p: called.append(p))
    c = _conn()
    r = m.sync_new_shares(c, dry_run=True, today=date(2026, 12, 10))
    assert [a["code"] for a in r["added_stocks"]] == ["301999"]
    assert r["added_stocks"][0]["market"] == "SZ"
    assert r["not_yet_listed"] == 1 and r["skipped"] == 1
    assert called == []
    assert c.execute("SELECT COUNT(*) FROM stocks").fetchone()[0] == 1


def test_real_run_registers_and_onboards(monkeypatch):
    c = _conn()
    monkeypatch.setattr(m, "fetch_new_share", lambda **k: ROWS)

    def reg(code, market, skip_existing=True):
        cur = c.execute("INSERT INTO stocks (code, name, market) VALUES (?, ?, ?)", (code, code, market))
        return {"status": "added", "stock_id": cur.lastrowid}

    jobs = []
    monkeypatch.setattr(m, "register_stock", reg)
    monkeypatch.setattr(m, "run_onboard_job", lambda p: jobs.append(p) or {"ok": 1})
    r = m.sync_new_shares(c, today=date(2026, 12, 10))
    assert r["added"] == 1
    assert c.execute("SELECT name, list_date, market FROM stocks WHERE code='301999'").fetchone() == ("新股甲", "2026-12-08", "SZ")
    assert jobs and jobs[0]["stock_ids"] == [r["added_stocks"][0]["stock_id"]]
