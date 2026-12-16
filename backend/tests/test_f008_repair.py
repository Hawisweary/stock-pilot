"""f008_repair:只认被估值单项顶替的日子,换回估值引擎的分,备份后能原样恢复(临时库)。"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import scripts.f008_repair as fr  # noqa: E402
from db_util import connect_db  # noqa: E402


@pytest.fixture
def conn(tmp_path):
    c = connect_db(write=True, path=str(tmp_path / "t.db"))
    c.executescript("""
        CREATE TABLE factor_scores (stock_id INT, calc_date TEXT, value_score REAL);
        CREATE TABLE valuation_scores (stock_id INT, date TEXT, composite_score REAL);
        CREATE TABLE comprehensive_scores (stock_id INT, calc_date TEXT, val_score REAL);
        CREATE TABLE factor_values (stock_id INT, date TEXT, factor_id TEXT, value REAL, rank INT,
            PRIMARY KEY (stock_id, date, factor_id));
        CREATE TABLE factor_values_wide (stock_id INT, calc_date TEXT, f007 REAL, f008 REAL);
    """)
    for s in range(1, 301):
        c.execute("INSERT INTO factor_scores VALUES (?,?,50)", (s, "2026-07-01"))
        if s != 300:  # 300 号没有估值引擎的分
            c.execute("INSERT INTO valuation_scores VALUES (?,?,?)", (s, "2026-10-21", 10 + s / 10))
            c.execute("INSERT INTO valuation_scores VALUES (?,?,?)", (s, "2026-10-23", 20 + s / 10))
        for d, v in (("2026-10-21", 10 + s / 10), ("2026-10-22", 50.0)):  # 10-21 好,10-22 坏
            c.execute("INSERT INTO comprehensive_scores VALUES (?,?,?)", (s, d, v))
            c.execute("INSERT INTO factor_values (stock_id,date,factor_id,value) VALUES (?,?,'F008',?)", (s, d, v))
            c.execute("INSERT INTO factor_values (stock_id,date,factor_id,value) VALUES (?,?,'F007',7)", (s, d))
            c.execute("INSERT INTO factor_values_wide VALUES (?,?,7,?)", (s, d, v))
    c.commit()
    yield c
    c.close()


def _dump(c):
    return [[tuple(r) for r in c.execute(f"SELECT * FROM {t} ORDER BY 1,2,3")]
            for t in ("comprehensive_scores", "factor_values", "factor_values_wide")]


def test_preview_apply_restore(conn):
    before = _dump(conn)
    bad = fr.scan(conn)
    assert [b["date"] for b in bad] == ["2026-10-22"] and bad[0]["with_source"] == 299
    r = fr.apply(conn, "20261217")
    assert r["bad_days"] == 1 and r["bad_days_after"] == 0 and r["f008_written"] == 299 and r["no_source"] == 1
    q = "SELECT {} FROM {} WHERE stock_id=? AND {}='2026-10-22'"
    assert conn.execute(q.format("val_score", "comprehensive_scores", "calc_date"), (5,)).fetchone()[0] == 10.5  # 不用 10-23 的
    assert conn.execute(q.format("f008", "factor_values_wide", "calc_date"), (5,)).fetchone()[0] == 10.5
    assert conn.execute("SELECT value FROM factor_values WHERE factor_id='F008' AND date='2026-10-22' AND stock_id=5").fetchone()[0] == 10.5
    assert conn.execute(q.format("val_score", "comprehensive_scores", "calc_date"), (300,)).fetchone()[0] is None
    with pytest.raises(SystemExit):
        fr.apply(conn, "20261217")
    fr.restore(conn, "20261217")
    assert _dump(conn) == before
