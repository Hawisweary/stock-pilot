"""factor_collision_cleanup:按合成算法精确认出被覆盖的日子,备份后替换 / 删除,登记改回内置。"""
import json
import os
import sqlite3
import sys

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import scripts.factor_collision_cleanup as fcc

DATES = ["2026-10-12", "2026-10-13", "2026-10-14", "2026-10-15"]
N = 30


def _db(tmp_path):
    rng = np.random.default_rng(3)
    db = tmp_path / "f.db"
    c = sqlite3.connect(db)
    c.executescript("""
        CREATE TABLE stocks (id INTEGER PRIMARY KEY, code TEXT);
        CREATE TABLE factor_registry (id INTEGER PRIMARY KEY AUTOINCREMENT, factor_id TEXT UNIQUE,
                                      name TEXT, category TEXT, formula TEXT);
        CREATE TABLE factor_values (stock_id INTEGER, date TEXT, factor_id TEXT, value REAL, rank INTEGER,
                                    PRIMARY KEY (stock_id, date, factor_id));
    """)
    c.executemany("INSERT INTO stocks VALUES (?,?)", [(i, f"{600000 + i}") for i in range(1, N + 1)])
    c.execute("INSERT INTO factor_registry (factor_id,name,category,formula) VALUES (?,?,?,?)",
              ("F016", "tech_multi_equal", "合成",
               json.dumps({"method": "equal", "inputs": ["F010", "F011", "F012", "F013"]})))
    c.execute("INSERT INTO factor_registry (factor_id,name,category,formula) VALUES (?,?,?,?)",
              ("F023", "tech_multi_ic_ir", "合成",
               json.dumps({"method": "ic_ir", "inputs": ["F010", "F012"], "weights": {"F010": 0.75, "F012": 0.25}})))
    c.execute("INSERT INTO factor_registry (factor_id,name,category,formula) VALUES ('F009','momentum_20d','动量','x')")
    # 旧分配法留下的重复登记(要删)+ 不该动的:F900 现用合成、F050 别的派生因子(因子组合)
    c.executemany("INSERT INTO factor_registry (factor_id,name,category,formula) VALUES (?,?,'合成','{}')",
                  [("F034", "tech_multi_ic_ir"), ("F120", "tech_multi_rolling"), ("F900", "tech_multi_equal"),
                   ("F050", "my_combo")])
    rows = []
    for d in DATES:
        for sid in range(1, N + 1):
            ins = {f: round(float(rng.normal(10, 5)), 2) for f in ("F010", "F011", "F012", "F013")}
            rows += [(sid, d, f, v) for f, v in ins.items()]
            if d == "2026-10-13":  # F016 当天被等权合成覆盖
                rows.append((sid, d, "F016", round(sum(ins.values()) / 4, 2)))
            else:
                rows.append((sid, d, "F016", round(float(rng.normal(0, 30)), 2)))
            if d == "2026-10-14":  # F023 当天被加权合成覆盖
                rows.append((sid, d, "F023", round((ins["F010"] * 0.75 + ins["F012"] * 0.25), 2)))
            else:
                rows.append((sid, d, "F023", round(float(rng.uniform(10, 60)), 2)))
    for fid in ("F034", "F120", "F900", "F050"):
        rows += [(sid, DATES[0], fid, 1.0) for sid in range(1, N + 1)]
    c.executemany("INSERT INTO factor_values (stock_id,date,factor_id,value) VALUES (?,?,?,?)", rows)
    c.commit()
    c.close()
    return db


class _Lib:
    def read(self, symbol, date_range=None, columns=None):
        idx = pd.MultiIndex.from_product(
            [pd.to_datetime(DATES), [f"{600000 + i}.SH" for i in range(1, N + 1)]], names=["trade_date", "ts_code"])
        df = pd.DataFrame({"F016": np.arange(len(idx), dtype=float) / 7}, index=idx)
        lo, hi = date_range
        df = df[(df.index.get_level_values(0) >= lo) & (df.index.get_level_values(0) <= hi)]

        class R:
            data = df[columns]
        return R()


def test_plan_finds_exact_overwritten_days(tmp_path):
    db = _db(tmp_path)
    p = fcc.plan(sqlite3.connect(db))
    by = {it["factor_id"]: it for it in p["items"]}
    assert by["F016"]["dates"] == ["2026-10-13"] and by["F016"]["action"] == "replace"
    assert by["F023"]["dates"] == ["2026-10-14"] and by["F023"]["action"] == "delete"
    assert p["registry_fix"] == ["F016", "F023"]
    assert p["duplicates"] == ["F034", "F120"] and p["duplicate_values"] == 2 * N


def test_apply_backs_up_replaces_deletes_and_fixes_registry(tmp_path):
    db = _db(tmp_path)
    p = fcc.plan(sqlite3.connect(db))
    before = sqlite3.connect(db).execute("SELECT COUNT(*) FROM factor_values").fetchone()[0]
    r = fcc.apply(str(db), p, tag="T", lib=_Lib())
    assert r["factors"]["F016"] == {"dates": 1, "deleted": N, "inserted": N}
    assert r["factors"]["F023"] == {"dates": 1, "deleted": N, "inserted": 0}
    assert r["backup_rows"] == 4 * N and r["registry_fixed"] == 2
    assert r["duplicates_removed"] == {"registry": 2, "values": 2 * N}
    c = sqlite3.connect(db)
    assert c.execute("SELECT COUNT(*) FROM factor_values").fetchone()[0] == before - 3 * N
    assert c.execute("SELECT COUNT(*) FROM factor_values WHERE factor_id IN ('F034','F120')").fetchone()[0] == 0
    assert c.execute("SELECT COUNT(*) FROM factor_values WHERE factor_id IN ('F900','F050')").fetchone()[0] == 2 * N
    assert {r[0] for r in c.execute("SELECT factor_id FROM factor_registry")} == {
        "F009", "F016", "F023", "F900", "F050"}
    v = c.execute("SELECT value FROM factor_values WHERE factor_id='F016' AND date='2026-10-13' AND stock_id=1"
                  ).fetchone()[0]
    assert v == round((N * 1 + 0) / 7, 2)  # 第 2 天第 1 只 = 索引 N
    assert c.execute("SELECT COUNT(*) FROM factor_values WHERE factor_id='F023' AND date='2026-10-14'"
                     ).fetchone()[0] == 0
    assert c.execute("SELECT name, category FROM factor_registry WHERE factor_id='F016'").fetchone() == (
        "momentum_60d", "动量")
    assert c.execute("SELECT name FROM factor_registry WHERE factor_id='F009'").fetchone()[0] == "momentum_20d"
    assert c.execute("SELECT COUNT(*) FROM factor_registry_bak_T").fetchone()[0] == 7
    # 其它日子不动
    assert c.execute("SELECT COUNT(*) FROM factor_values WHERE factor_id='F016' AND date<>'2026-10-13'"
                     ).fetchone()[0] == 3 * N


def test_apply_refuses_when_backup_exists(tmp_path):
    db = _db(tmp_path)
    p = fcc.plan(sqlite3.connect(db))
    fcc.apply(str(db), p, tag="T", lib=_Lib())
    before = sqlite3.connect(db).execute("SELECT COUNT(*) FROM factor_values").fetchone()[0]
    with pytest.raises(SystemExit, match="已存在"):
        fcc.apply(str(db), p, tag="T", lib=_Lib())
    assert sqlite3.connect(db).execute("SELECT COUNT(*) FROM factor_values").fetchone()[0] == before


def test_runbook_rollback_sql_restores_original(tmp_path):
    db = _db(tmp_path)
    c = sqlite3.connect(db)
    orig_v = c.execute("SELECT * FROM factor_values ORDER BY 1,2,3").fetchall()
    orig_r = c.execute("SELECT * FROM factor_registry ORDER BY 1").fetchall()
    c.close()
    fcc.apply(str(db), fcc.plan(sqlite3.connect(db)), tag="T", lib=_Lib())
    c = sqlite3.connect(db)
    c.executescript("""BEGIN IMMEDIATE;
DELETE FROM factor_values WHERE (factor_id, date) IN (SELECT DISTINCT factor_id, date FROM factor_values_collision_bak_T);
INSERT INTO factor_values SELECT * FROM factor_values_collision_bak_T;
DELETE FROM factor_registry; INSERT INTO factor_registry SELECT * FROM factor_registry_bak_T;
COMMIT;""")
    assert c.execute("SELECT * FROM factor_values ORDER BY 1,2,3").fetchall() == orig_v
    assert c.execute("SELECT * FROM factor_registry ORDER BY 1").fetchall() == orig_r
