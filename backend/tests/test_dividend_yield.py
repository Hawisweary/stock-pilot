"""股息率:每 10 股换算、没分红 = 0、空值不填、历史修正。"""
import sqlite3
from datetime import date, timedelta

import pandas as pd

from scripts import dividend_yield_repair as rep
from services.data_fetcher import DataFetcher


def _days_ago(n):
    return (date.today() - timedelta(days=n)).isoformat()


def test_calc_from_history(monkeypatch):
    hist = []
    monkeypatch.setattr("services.data_sources.dividend_history", lambda code, page_size=10: hist)
    f = lambda: DataFetcher._calc_dividend_yield(None, "600036", 40.0)  # noqa: E731
    assert f() is None                                                        # 取不到记录:不知道,不能当 0
    hist += [{"date": _days_ago(-20), "bonus_rmb": 99}, {"date": "None", "bonus_rmb": 99},       # 还没除息、没定日子的不算
             {"date": _days_ago(30), "bonus_rmb": 10.0}, {"date": _days_ago(200), "bonus_rmb": 10.0}, {"date": _days_ago(400), "bonus_rmb": 20.0}]
    assert f() == 5.0                                                         # 每 10 股派 20 元 → 每股 2 元 ÷ 40
    del hist[:4]
    assert f() == 0.0                                                         # 有记录,近 12 个月没分


def test_tushare_blank_is_zero():
    from services.tushare_adapter import _parse_daily_basic_row

    r = _parse_daily_basic_row({"dv_ratio": float("nan"), "dv_ttm": None, "pe_ttm": 10.0})
    assert r["dividend_yield"] == 0.0 and r["dividend_yield_ttm"] == 0.0
    assert _parse_daily_basic_row({"dv_ratio": 3.2, "dv_ttm": 2.1})["dividend_yield"] == 3.2


def test_repair_only_two_columns_and_restore(tmp_path):
    conn = sqlite3.connect(tmp_path / "t.db")
    conn.executescript("""CREATE TABLE stocks (id INTEGER PRIMARY KEY, code TEXT, market TEXT);
        CREATE TABLE valuation_snapshots (id INTEGER PRIMARY KEY, stock_id INTEGER, as_of_date TEXT, source TEXT, pb REAL,
                                          dividend_yield REAL, dividend_yield_ttm REAL);
        INSERT INTO stocks VALUES (1,'600036','A'),(2,'300158','A'),(3,'600519','A');
        INSERT INTO valuation_snapshots VALUES (1,1,'2026-10-15','tencent',1,23.58,NULL),(2,2,'2026-10-17','tushare',2,541.08,NULL),
            (3,3,'2026-10-15','tushare',3,4.1,4.2),(4,3,'2026-12-20','tushare',3,4.1,4.2);""")
    raw = pd.DataFrame({"day": pd.to_datetime(["2026-10-14", "2026-10-16", "2026-10-15", "2026-10-16"]),
                        "ts_code": ["600036.SH", "300158.SZ", "600519.SH", "600036.SH"],
                        "dv_ratio": [4.83, None, 4.1, 9.9], "dv_ttm": [4.87, None, 4.2, 9.9]})
    d = rep.right_values(rep.load_rows(conn), raw)
    bad = d[rep.changed(d)]
    assert sorted(bad["id"]) == [1, 2, 4]                                     # 3 本来就对;4 附近没有原始数据 → 写成空
    before = conn.execute("SELECT * FROM valuation_snapshots").fetchall()
    rep.write(conn, bad["id"], bad["new_dividend_yield"], bad["new_dividend_yield_ttm"])
    assert conn.execute("SELECT pb, dividend_yield, dividend_yield_ttm FROM valuation_snapshots ORDER BY id").fetchall() == [
        (1, 4.83, 4.87), (2, 0, 0), (3, 4.1, 4.2), (3, None, None)]           # 只用当天及以前,不会拿 10-16 的 9.9
    bad[["id", *rep.COLS]].to_csv(tmp_path / "b.csv", index=False)
    b = pd.read_csv(tmp_path / "b.csv")
    rep.write(conn, b["id"], b[rep.COLS[0]], b[rep.COLS[1]])
    assert conn.execute("SELECT * FROM valuation_snapshots").fetchall() == before
