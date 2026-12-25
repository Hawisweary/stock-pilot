"""最新一天是"半行"(只有维度分,quality_score / composite_v5 为空)时,选股要退回上一个有 V5 的评分日。"""
from __future__ import annotations

import sqlite3

import pytest

from services import strategy_selector as ss
from services.score_sql import per_stock_latest_v5_join
from services.v5_score_query import fetch_latest_top_n, resolve_score_spec


@pytest.fixture()
def conn():
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    c.executescript("""
        CREATE TABLE stocks (id INTEGER PRIMARY KEY, code TEXT, name TEXT, is_active INTEGER, industry_sw TEXT);
        CREATE TABLE comprehensive_scores (id INTEGER PRIMARY KEY, stock_id INTEGER, calc_date TEXT, composite_v5 REAL,
            quality_score REAL, veto_status TEXT, v5_breakdown_json TEXT, fundamental_score REAL, val_score REAL);
        CREATE TABLE factor_values (stock_id INTEGER, factor_id TEXT, date TEXT, value REAL);
        CREATE TABLE stock_daily_quotes (stock_id INTEGER, trade_date TEXT, close REAL);
    """)
    for i in range(1, 13):
        c.execute("INSERT INTO stocks VALUES (?,?,?,1,'电子')", (i, f"{600000 + i}", f"股{i}"))
        c.execute("INSERT INTO comprehensive_scores (stock_id, calc_date, composite_v5, quality_score, fundamental_score) "
                  "VALUES (?, '2026-12-17', ?, 60, 50)", (i, 50 + i))
        # 12-18 是半行:只有维度分
        c.execute("INSERT INTO comprehensive_scores (stock_id, calc_date, fundamental_score, val_score) VALUES (?, '2026-12-18', 50, 40)", (i,))
        c.execute("INSERT INTO factor_values VALUES (?, 'F020', '2026-12-18', ?)", (i, 20 + i))
    return c


def test_reversal_skips_half_row(conn):
    got = ss._select_reversal(conn, 20.0, 10)
    assert len(got) == 10


def test_reversal_skips_below_one_yuan(conn):
    conn.executemany("INSERT INTO stock_daily_quotes VALUES (?,?,?)", [
        (12, "2026-12-17", 1.2), (12, "2026-12-18", 0.56),      # 跌得最多,但收盘已经低于 1 元
        (11, "2026-12-17", 0.9), (11, "2026-12-18", 1.0),       # 回到 1 元,可以选
        (10, "2026-12-19", 0.5)])                               # 因子日期之后的价格不看
    got = [r.code for r in ss._select_reversal(conn, 20.0, 3)]
    assert got == ["600011", "600010", "600009"]


def test_v5_top_n_uses_last_day_with_v5(conn):
    rows = fetch_latest_top_n(conn, resolve_score_spec("composite"), 0, 5)
    assert [r["code"] for r in rows] == ["600012", "600011", "600010", "600009", "600008"]


def test_sector_join_reads_last_v5_row(conn):
    r = conn.execute(f"SELECT COUNT(cs.composite_v5) FROM stocks s {per_stock_latest_v5_join('cs')}").fetchone()[0]
    assert r == 12
