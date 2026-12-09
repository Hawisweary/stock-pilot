"""corp_action_history_preview:按成交记录还原除权前持股,算启用日之前少记的分红 / 送转。"""
import os
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scripts.corp_action_history_preview import find_missed, holdings_before, summarize


def test_holdings_before_uses_trades_strictly_before_ex_date():
    t = [("2026-06-01", "BUY", 1000), ("2026-06-10", "SELL", 400), ("2026-06-15", "BUY", 100)]
    assert holdings_before(t, "2026-06-10") == 1000      # 除权日当天卖的仍算除权前持有
    assert holdings_before(t, "2026-06-11") == 600
    assert holdings_before(t, "2026-06-15") == 600
    assert holdings_before(t, "2026-05-30") == 0


def _db(tmp_path):
    c = sqlite3.connect(tmp_path / "a.db")
    c.executescript("""
        CREATE TABLE stocks (id INTEGER PRIMARY KEY, code TEXT, name TEXT);
        CREATE TABLE portfolios (id INTEGER PRIMARY KEY, name TEXT, initial_cash REAL);
        CREATE TABLE portfolio_lots (id INTEGER PRIMARY KEY, portfolio_id INT, stock_id INT, shares INT,
                                     avg_cost REAL, buy_date TEXT);
        CREATE TABLE trade_journal (id INTEGER PRIMARY KEY, portfolio_id INT, stock_id INT, trade_date TEXT,
                                    action TEXT, shares INT);
        CREATE TABLE stock_ex_rights (stock_id INT, ex_date TEXT, cash_div REAL, bonus_ratio REAL, transfer_ratio REAL);
        CREATE TABLE stock_daily_quotes (stock_id INT, trade_date TEXT, close REAL);
        INSERT INTO stocks VALUES (1,'999001','A'),(2,'999002','B');
        INSERT INTO portfolios VALUES (10,'动量',100000);
        INSERT INTO trade_journal (portfolio_id, stock_id, trade_date, action, shares) VALUES
            (10,1,'2026-06-01','BUY',1000),(10,1,'2026-07-01','SELL',1000),(10,2,'2026-06-20','BUY',500);
        INSERT INTO portfolio_lots (portfolio_id, stock_id, shares, avg_cost, buy_date) VALUES (10,2,500,10,'2026-06-20');
        INSERT INTO stock_ex_rights VALUES
            (1,'2026-06-15',0.5,3,2),      -- 持有 1000:分红 500、送转 500 股
            (1,'2026-08-01',0.5,0,0),      -- 已卖光:不算
            (2,'2026-06-10',1.0,0,0),      -- 还没买:不算
            (2,'2026-07-10',0.2,0,0),      -- 持有 500:分红 100
            (2,'2026-12-10',0.3,0,0);      -- 启用日之后:由每日任务处理,不算
        INSERT INTO stock_daily_quotes VALUES (1,'2026-06-15',8.0);
    """)
    return c


def test_find_and_summarize(tmp_path):
    c = _db(tmp_path)
    items = find_missed(c, "2026-12-04")
    assert [(i["code"], i["ex_date"], i["held"], i["cash"], i["bonus_shares"]) for i in items] == [
        ("999001", "2026-06-15", 1000, 500.0, 500), ("999002", "2026-07-10", 500, 100.0, 0)]
    r = summarize(c, items)
    s = r["portfolios"][10]
    assert s["events"] == 2 and s["cash"] == 600.0 and s["bonus_value_est"] == 4000.0
    assert s["total_est"] == 4600.0 and s["pct_of_initial"] == 4.6
    assert [i["still_held"] for i in r["items"]] == [False, True]
