"""补记启用日之前少记的分红 / 送转(scripts/corp_action_backfill.py):两种送转补法、链式、备份、恢复。"""
import sqlite3

import pytest

from scripts import corp_action_backfill as cb


def _db(tmp_path):
    db = tmp_path / "a.db"
    c = sqlite3.connect(db)
    c.executescript("""
        CREATE TABLE stocks (id INTEGER PRIMARY KEY, code TEXT, name TEXT);
        CREATE TABLE portfolios (id INTEGER PRIMARY KEY, name TEXT, initial_cash REAL, cash REAL);
        CREATE TABLE portfolio_lots (id INTEGER PRIMARY KEY, portfolio_id INT, stock_id INT, shares INT,
                                     avg_cost REAL, buy_date TEXT);
        CREATE TABLE portfolio_positions (portfolio_id INT, stock_id INT, shares INT);
        CREATE TABLE portfolio_corp_actions (portfolio_id INT, stock_id INT, ex_date TEXT, shares_before INT,
                                             shares_added INT, cash REAL, applied_at TEXT,
                                             PRIMARY KEY (portfolio_id, stock_id, ex_date));
        CREATE TABLE corp_action_meta (key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE trade_journal (id INTEGER PRIMARY KEY, portfolio_id INT, stock_id INT, action TEXT, shares INT,
                                    price REAL, trade_date TEXT, code TEXT, name TEXT, commission REAL, tax REAL,
                                    cash_delta REAL, reason TEXT);
        CREATE TABLE stock_ex_rights (stock_id INT, ex_date TEXT, cash_div REAL, bonus_ratio REAL, transfer_ratio REAL);
        CREATE TABLE stock_daily_quotes (stock_id INT, trade_date TEXT, close REAL);
        INSERT INTO corp_action_meta VALUES ('start_date', '2026-12-04');
        INSERT INTO stocks VALUES (1,'999001','卖过'),(2,'999002','一直拿着');
        INSERT INTO portfolios VALUES (10,'海龟',100000,5000);
        INSERT INTO trade_journal (portfolio_id, stock_id, action, shares, price, trade_date) VALUES
            (10,1,'BUY',1000,10,'2026-06-01'),(10,1,'SELL',600,9,'2026-07-01'),(10,1,'SELL',400,11,'2026-07-02'),
            (10,2,'BUY',300,20,'2026-06-01'),(10,2,'BUY',200,21,'2026-06-05');
        INSERT INTO portfolio_lots (id, portfolio_id, stock_id, shares, avg_cost, buy_date) VALUES
            (1,10,2,300,20,'2026-06-01'),(2,10,2,200,21,'2026-06-05');
        INSERT INTO stock_ex_rights VALUES
            (1,'2026-06-15',0.5,3,2),      -- 持有 1000、后来卖光:分红 500,送转 500 股按卖出均价 9.8 折现 4900
            (2,'2026-06-20',0.1,5,0),      -- 一直拿着 500:分红 50,送转 250 股补到两个批次(150 + 100)
            (2,'2026-07-20',0.2,0,0);      -- 送转之后再分红:按 750 股算 150
    """)
    c.commit()
    c.close()
    return str(db)


def test_plan_routes_and_chain(tmp_path):
    c = sqlite3.connect(_db(tmp_path))
    items = cb.plan(c, "2026-12-04")
    got = [(i["code"], i["ex_date"], i["held"], i["cash"], i["bonus"], i["route"], i["comp_cash"]) for i in items]
    assert got == [("999001", "2026-06-15", 1000, 500.0, 500, "cash", 4900.0),
                   ("999002", "2026-06-20", 500, 50.0, 250, "shares", 0.0),
                   ("999002", "2026-07-20", 750, 150.0, 0, "none", 0.0)]
    assert items[1]["lot_adds"] == [[1, 300, 150, 13.3333], [2, 200, 100, 14.0]]


def test_apply_then_restore(tmp_path, monkeypatch):
    db = _db(tmp_path)
    called = []
    monkeypatch.setattr("services.portfolio_svc._sync_positions_from_lots", lambda conn, pid: called.append(pid))
    snap = lambda: [sqlite3.connect(db).execute(f"SELECT * FROM {t} ORDER BY 1,2").fetchall()
                    for t in ("portfolios", "portfolio_lots", "portfolio_corp_actions", "trade_journal")]
    before = snap()
    items = cb.plan(sqlite3.connect(db), "2026-12-04")
    r = cb.apply(db, items, tag="T")
    assert r["cash_total"] == 5600.0 and r["journal_rows"] == 5 and called == [10]
    c = sqlite3.connect(db)
    assert c.execute("SELECT cash FROM portfolios").fetchone()[0] == 10600.0
    assert c.execute("SELECT shares FROM portfolio_lots ORDER BY id").fetchall() == [(450,), (300,)]
    assert c.execute("SELECT COUNT(*) FROM portfolio_corp_actions WHERE applied_at='backfill:T'").fetchone()[0] == 3
    assert cb.plan(c, "2026-12-04") == []                       # 再跑不重复
    with pytest.raises(SystemExit):
        cb.apply(db, items, tag="T")                            # 备份表已存在
    out = cb.restore(db, "T")
    assert out["journal_deleted"] == 5
    assert snap() == before


def test_refuses_without_comp_price(tmp_path):
    db = _db(tmp_path)
    items = cb.plan(sqlite3.connect(db), "2026-12-04")
    items[0]["comp_price"] = None
    with pytest.raises(SystemExit):
        cb.apply(db, items, tag="X")
    assert sqlite3.connect(db).execute("SELECT COUNT(*) FROM sqlite_master WHERE name LIKE '%cab_bak%'").fetchone()[0] == 0
