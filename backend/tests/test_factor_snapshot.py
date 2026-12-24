"""重算前留底 / 对比 / 退回(services/factor_snapshot.py)。临时 SQLite、临时 LMDB,不联网。"""
from __future__ import annotations

import json
import sqlite3

import numpy as np
import pandas as pd
import pytest

from services import factor_snapshot as fs

DAYS = [f"2026-03-{d:02d}" for d in range(2, 7)]


@pytest.fixture
def conn(tmp_path, monkeypatch):
    import config

    p = str(tmp_path / "t.db")
    for m in ("config", "db_util", "services.factor_factory", "services.factor_values_wide", "services.factor_expression"):
        monkeypatch.setattr(f"{m}.DB_PATH", p, raising=False)
    assert config.DB_PATH == p
    c = sqlite3.connect(p)
    c.executescript("""
        CREATE TABLE factor_registry (id INTEGER PRIMARY KEY, factor_id TEXT UNIQUE, name TEXT, category TEXT, formula TEXT);
        CREATE TABLE factor_values (stock_id INTEGER, date TEXT, factor_id TEXT, value REAL, rank INTEGER, PRIMARY KEY (stock_id, date, factor_id));
        CREATE TABLE factor_values_wide (stock_id INTEGER, calc_date TEXT, f009 REAL, f010 REAL, PRIMARY KEY (stock_id, calc_date));
        INSERT INTO factor_registry (factor_id, name, category, formula) VALUES ('F901','旧名','合成','旧公式'),('F009','动量','t','');
    """)
    rng = np.random.default_rng(1)
    for f in ("F009", "F901"):
        for d in DAYS:
            for s in range(1, 41):
                v = round(float(rng.normal()), 2)
                c.execute("INSERT INTO factor_values VALUES (?,?,?,?,?)", (s, d, f, v, s if s % 2 else None))
                if f == "F009":
                    c.execute("INSERT INTO factor_values_wide VALUES (?,?,?,7)", (s, d, v))
    c.execute("UPDATE factor_values SET value=NULL WHERE factor_id='F901' AND stock_id=3")
    c.commit()
    yield c
    c.close()


def dump(c, where="1"):
    return c.execute(f"SELECT * FROM factor_values WHERE {where} ORDER BY factor_id, date, stock_id").fetchall()


def test_take_nothing_to_save(conn):
    assert fs.take(conn, ["F999"], "x") is None and fs.compare(conn, None) is None and fs.listing(conn) == []


def test_unchanged_not_flagged_and_names_unique(conn):
    a, b = fs.take(conn, ["F901"], "一"), fs.take(conn, ["F901"], "二")
    assert a != b and {m["reason"] for m in fs.listing(conn)} == {"一", "二"}
    r = fs.compare(conn, a)["factors"]["F901"]
    assert r["same"] == 1.0 and r["rank_corr"] == 1.0 and not r["flag"] and r["old"] == 39 * 5
    assert not conn.in_transaction                                  # 不占写锁


@pytest.mark.parametrize("sql,flag", [
    ("UPDATE factor_values SET value=-value WHERE factor_id='F901'", True),
    ("DELETE FROM factor_values WHERE factor_id='F901' AND date='2026-03-02'", True),
    ("UPDATE factor_values SET value=-value WHERE factor_id='F901' AND date='2026-03-04'", True),   # 只有一天坏掉
    ("UPDATE factor_values SET value=value*3+1 WHERE factor_id='F901'", False),   # 排名没变,只是换了量纲
])
def test_flag(conn, sql, flag):
    s = fs.take(conn, ["F901"], "x")
    conn.execute(sql)
    out = fs.compare(conn, s)
    assert (out["flagged"] == ["F901"]) is flag
    assert fs.listing(conn)[0]["flagged"] == out["flagged"]         # 结果写回留底


def test_restore_exact_and_undoable(conn):
    before, other = dump(conn, "factor_id='F901'"), dump(conn, "factor_id='F009'")
    s = fs.take(conn, ["F901"], "x")
    conn.execute("DELETE FROM factor_values WHERE factor_id='F901' AND stock_id<9")
    conn.execute("UPDATE factor_values SET value=9 WHERE factor_id='F901'")
    conn.execute("INSERT INTO factor_values VALUES (99,'2026-03-03','F901',1,1),(1,'2026-03-09','F901',5,1)")
    conn.execute("UPDATE factor_registry SET formula='新公式' WHERE factor_id='F901'")
    conn.commit()
    changed = dump(conn)
    p = fs.restore(conn, s)
    assert not p["applied"] and p["later_rows_untouched"] == 1 and dump(conn) == changed
    r = fs.restore(conn, s, apply=True)
    assert r["matches_snapshot"] and dump(conn, "factor_id='F901' AND date<'2026-03-09'") == before
    assert dump(conn, "date='2026-03-09'") == [(1, "2026-03-09", "F901", 5.0, 1)]      # 之后的日子不动
    assert dump(conn, "factor_id='F009'") == other
    assert conn.execute("SELECT formula FROM factor_registry WHERE factor_id='F901'").fetchone()[0] == "旧公式"
    fs.restore(conn, r["undo_snapshot"], apply=True)
    assert dump(conn) == changed


def test_restore_wide_table(conn):
    w = conn.execute("SELECT * FROM factor_values_wide ORDER BY 2,1").fetchall()
    s = fs.take(conn, ["F009"], "x", since="2026-03-04")
    conn.execute("UPDATE factor_values SET value=1 WHERE factor_id='F009' AND date>='2026-03-04'")
    conn.execute("UPDATE factor_values_wide SET f009=1 WHERE calc_date>='2026-03-04'")
    conn.commit()
    fs.restore(conn, s, apply=True)
    assert conn.execute("SELECT * FROM factor_values_wide ORDER BY 2,1").fetchall() == w


def test_failed_take_leaves_nothing_and_raises(conn, monkeypatch):
    monkeypatch.setattr(pd.DataFrame, "to_parquet", lambda *a, **k: (_ for _ in ()).throw(OSError("磁盘满")))
    with pytest.raises(OSError):
        fs.take(conn, ["F901"], "x")
    assert list(fs.root(conn).iterdir()) == []


def test_bad_name_and_prune(conn):
    s = fs.take(conn, ["F901"], "x")
    for bad in ("nope", "../t", ".x"):
        with pytest.raises(FileNotFoundError):
            fs.load(conn, bad)
    p = fs.root(conn) / s / "meta.json"
    p.write_text(json.dumps({**json.loads(p.read_text()), "taken_at": "2020-01-01T00:00:00+08:00"}))
    new = fs.take(conn, ["F901"], "y")
    assert fs.prune(conn, 180) == [s] and len(fs.listing(conn)) == 2
    fs.prune(conn, 180, apply=True)
    assert [m["id"] for m in fs.listing(conn)] == [new]


def test_expression_formula_is_frozen(conn):
    from services import factor_expression as fe

    fe.ensure_expression_tables(conn)
    conn.execute("INSERT INTO factor_expressions (factor_id, name, formula, kind) VALUES ('F950','a','Mean($close, 5) / $close','time_series')")
    conn.commit()
    r = fe.compute_expression("Mean($close, 10) / $close", "a", factor_id="F950")
    assert "不能换公式" in r.get("error", "")
    assert conn.execute("SELECT formula FROM factor_expressions").fetchall() == [("Mean($close, 5) / $close",)]


def test_arctic_symbol(tmp_path):
    pytest.importorskip("arcticdb")
    from scripts import factor_snapshot as cli
    from services import arctic_store as st

    uri = f"lmdb://{tmp_path / 'a'}?map_size=500MB"
    lib = st.get_library(st.LIB_CN, uri=uri)
    assert fs.take_symbol(lib, "factor_tech") is None
    idx = pd.MultiIndex.from_product([pd.bdate_range("2024-12-25", periods=10), [f"{i:06d}.SZ" for i in range(40)]], names=st.INDEX)
    old = pd.DataFrame({"F009": np.arange(400) % 37 * 1.0, "F010": np.arange(400) % 11 * 1.0}, index=idx)
    lib.write("factor_tech", old, metadata={"version": "v1"})
    lib.write("other", old)
    s = fs.take_symbol(lib, "factor_tech")
    assert lib.list_symbols(snapshot_name=s) == ["factor_tech"] and cli._symbol(s) == "factor_tech"
    lib.write("factor_tech", old.assign(F010=-old.F010), metadata={"version": "v2"}, prune_previous_versions=True)
    r = fs.compare_symbol(lib, "factor_tech", s)
    assert r["flagged"] == ["F010"] and r["factors"]["F009"]["same"] == 1.0
    assert not fs.restore_symbol(lib, "factor_tech", s, uri)["applied"]
    out = fs.restore_symbol(lib, "factor_tech", s, uri, apply=True)
    got = lib.read("factor_tech")
    pd.testing.assert_frame_equal(got.data, old)
    assert got.metadata["version"] == "v1" and out["undo_snapshot"] in lib.list_snapshots() and out["undo_snapshot"] != s
