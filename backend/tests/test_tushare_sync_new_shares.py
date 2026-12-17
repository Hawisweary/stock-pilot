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


def test_main_initializes_db_before_registering(monkeypatch, tmp_path):
    """从命令行单独跑:走真的 register_stock(以前没初始化数据库,每晚报错)。"""
    import sqlite3 as sq
    import sys

    import config
    import database

    path = str(tmp_path / "t.db")
    monkeypatch.setattr(config, "DB_PATH", path)
    monkeypatch.setattr(database, "DB_PATH", path)
    monkeypatch.setattr(database, "_conn", None)
    monkeypatch.setattr(m, "_today_cn", lambda: date(2026, 12, 10))
    monkeypatch.setattr(m, "fetch_new_share", lambda **k: ROWS)
    jobs = []
    monkeypatch.setattr(m, "run_onboard_job", lambda p: jobs.append(p) or {"ok": True})
    monkeypatch.setattr(sys, "argv", ["x"])
    m.main()
    database._conn.close()
    got = sq.connect(path).execute("SELECT code, name, market, list_date, is_active FROM stocks ORDER BY code").fetchall()
    assert got == [("301999", "新股甲", "SZ", "2026-12-08", 1), ("600001", "老股", "SH", "2026-11-20", 1)]
    assert len(jobs) == 1 and jobs[0]["auto_score"] is False and jobs[0]["fetch_only"] is True


def test_main_dry_run_does_not_init(monkeypatch, tmp_path):
    import sys

    import config
    import database

    path = str(tmp_path / "t.db")
    c = sqlite3.connect(path)
    c.execute("CREATE TABLE stocks (code TEXT)")
    c.commit()
    monkeypatch.setattr(config, "DB_PATH", path)
    monkeypatch.setattr(database, "init", lambda *a: (_ for _ in ()).throw(AssertionError("dry-run 不该初始化")))
    monkeypatch.setattr(m, "fetch_new_share", lambda **k: ROWS)
    monkeypatch.setattr(sys, "argv", ["x", "--dry-run"])
    m.main()
    assert c.execute("SELECT COUNT(*) FROM stocks").fetchone()[0] == 0


def test_bj_stock_uses_same_market_as_existing_rows():
    assert [m._market_from_code(c) for c in ("920097", "688845", "301661", "001246")] == ["A", "SH", "SZ", "SZ"]


def test_fetch_only_skips_valuation_and_scores(monkeypatch):
    """批量补新股:不写估值快照(否则周末补会多出只有几十只的日期)、不触发评分 / 补缺口。"""
    import services.onboard_service as ob

    seen = {}
    monkeypatch.setattr(ob, "execute_sql", lambda *a: [{"id": 7, "code": "301999", "market": "SZ"}])
    monkeypatch.setattr(ob, "_prefetch_quotes", lambda rows: (_ for _ in ()).throw(AssertionError("不该写估值快照")))
    monkeypatch.setattr(ob.fetch_job, "start_job", lambda sid: None)
    monkeypatch.setattr(ob.fetch_job, "sync_fetch_one",
                        lambda *a, plan=None, **k: seen.update(plan=plan) or {"status": "success"})
    monkeypatch.setattr(ob.fetch_job, "complete_job", lambda sid, r, **k: seen.update(done=k))
    monkeypatch.setattr(ob, "_run_factor", lambda ids, **k: seen.update(factor=(ids, k)) or {"ok": True})
    r = ob.run_onboard_job({"stock_ids": [7], "auto_score": False, "fetch_only": True})
    assert r["ok_stock_ids"] == [7]
    assert seen["plan"].fetch_valuation is False and seen["plan"].skip_factor and seen["plan"].fetch_quotes
    assert seen["done"] == {"auto_score": False, "sync_gaps": False, "inline_v5": False}
    assert seen["factor"] == ([7], {"sync_comprehensive": False})
