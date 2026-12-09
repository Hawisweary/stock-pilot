"""派生因子编号:从 F900 起,不再和内置技术因子 F016–F031 撞号。"""
import os
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from services.factor_ids import allocate_synthetic_ids, is_builtin_id


def _conn(ids):
    c = sqlite3.connect(":memory:")
    c.execute("CREATE TABLE factor_registry (factor_id TEXT UNIQUE, name TEXT, category TEXT, formula TEXT)")
    c.executemany("INSERT INTO factor_registry VALUES (?,?,?,?)", [(i, i, "", "") for i in ids])
    return c


def test_builtin_range():
    assert is_builtin_id("F016") and is_builtin_id("F001") and is_builtin_id("F899")
    assert not is_builtin_id("F900") and not is_builtin_id("F1203")
    assert not is_builtin_id("F009_N") and not is_builtin_id("C1208_01") and not is_builtin_id(None)


def test_registry_with_only_score_factors_does_not_hand_out_f016():
    """当初撞号的场景:登记表只有 F001–F015。"""
    c = _conn([f"F{i:03d}" for i in range(1, 16)])
    assert allocate_synthetic_ids(c, 2) == ["F900", "F901"]


def test_continues_after_existing_synthetic_and_ignores_old_collisions():
    c = _conn(["F009", "F016", "F031", "F046", "F900", "F903", "F009_N", "C1208_01"])
    assert allocate_synthetic_ids(c, 1) == ["F904"]


def test_merge_equal_does_not_reuse_colliding_registry_row(tmp_path, monkeypatch):
    """登记表里 F016 名叫 tech_multi_equal(历史撞号):再合成时另取 F900,不写 F016。"""
    import services.factor_merge as fm

    db = tmp_path / "f.db"
    c = sqlite3.connect(db)
    c.executescript("""
        CREATE TABLE factor_registry (id INTEGER PRIMARY KEY AUTOINCREMENT, factor_id TEXT UNIQUE,
                                      name TEXT, category TEXT, formula TEXT);
        CREATE TABLE factor_values (stock_id INTEGER, date TEXT, factor_id TEXT, value REAL, rank INTEGER,
                                    PRIMARY KEY (stock_id, date, factor_id));
        CREATE TABLE stocks (id INTEGER PRIMARY KEY, code TEXT, is_active INTEGER);
        INSERT INTO factor_registry (factor_id, name, category, formula) VALUES ('F016','tech_multi_equal','合成','');
    """)
    for sid in (1, 2, 3):
        c.execute("INSERT INTO stocks VALUES (?,?,1)", (sid, f"00000{sid}"))
        for fid, v in (("F010", sid), ("F011", sid * 2), ("F016", 99.0)):
            c.execute("INSERT INTO factor_values VALUES (?,?,?,?,NULL)", (sid, "2026-12-08", fid, v))
    c.commit()
    c.close()

    monkeypatch.setattr(fm, "FACTOR_MERGE_ENABLED", True)
    monkeypatch.setattr(fm, "_check_sample", lambda ids: None)
    monkeypatch.setattr(fm, "init_factor_store", lambda: sqlite3.connect(db))
    r = fm.merge_factors_equal(["F010", "F011"], "tech_multi_equal")
    assert r["factor_id"] == "F900", r
    c = sqlite3.connect(db)
    assert c.execute("SELECT COUNT(*) FROM factor_values WHERE factor_id='F016' AND value=99.0").fetchone()[0] == 3
    assert c.execute("SELECT COUNT(*) FROM factor_values WHERE factor_id='F900'").fetchone()[0] == 3


def test_merge_output_id_reuses_same_name_f900_and_skips_old_duplicates():
    from services.factor_ids import merge_output_id

    c = sqlite3.connect(":memory:")
    c.execute("CREATE TABLE factor_registry (id INTEGER PRIMARY KEY AUTOINCREMENT, factor_id TEXT UNIQUE, "
              "name TEXT, category TEXT, formula TEXT)")
    c.executemany("INSERT INTO factor_registry (factor_id, name, category, formula) VALUES (?,?,'合成','old')",
                  [("F017", "tech_multi_ic_ir"), ("F034", "tech_multi_ic_ir"), ("F218", "tech_multi_ic_ir"),
                   ("F900", "tech_multi_equal")])
    assert merge_output_id(c, "tech_multi_ic_ir", "ic_ir(a)") == ("F901", True)   # F017 撞号、F034/F218 旧重复都不沿用
    assert merge_output_id(c, "tech_multi_ic_ir", "ic_ir(b)") == ("F901", False)  # 第二天沿用
    assert merge_output_id(c, "tech_multi_equal", "equal(x)") == ("F900", False)
    assert merge_output_id(c, "tech_multi_rolling", "r") == ("F902", True)
    assert c.execute("SELECT formula FROM factor_registry WHERE factor_id='F901'").fetchone()[0] == "ic_ir(b)"
    assert c.execute("SELECT COUNT(*) FROM factor_registry").fetchone()[0] == 6
