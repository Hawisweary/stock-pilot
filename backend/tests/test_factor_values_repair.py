"""SQLite 技术因子值对照 factor_tech 体检 + 备份后替换 + 恢复(scripts/factor_values_repair.py)。"""
import json
import sqlite3

import numpy as np

from scripts import factor_values_repair as fr

N = 300
DAYS = ["2026-10-12", "2026-10-13", "2026-10-14"]


def _setup(tmp_path):
    db = tmp_path / "r.db"
    c = sqlite3.connect(db)
    c.executescript("""
        CREATE TABLE stocks (id INTEGER PRIMARY KEY, code TEXT);
        CREATE TABLE factor_values (stock_id INT, date TEXT, factor_id TEXT, value REAL, rank REAL,
                                    PRIMARY KEY (stock_id, date, factor_id));
        CREATE TABLE factor_values_wide (stock_id INT, calc_date TEXT, f011 REAL, f012 REAL, quality_flags TEXT,
                                         PRIMARY KEY (stock_id, calc_date));
        CREATE TABLE factor_registry (factor_id TEXT, name TEXT, category TEXT, formula TEXT);
    """)
    rng = np.random.default_rng(0)
    tech = {}
    for i in range(1, N + 1):
        c.execute("INSERT INTO stocks VALUES (?, ?)", (i, f"{600000 + i}"))
    for d in DAYS:
        tech[d] = {}
        for i in range(1, N + 1):
            good = {"F011": round(float(rng.normal()), 2), "F024": round(float(rng.normal()), 2)}
            tech[d][f"{600000 + i}"] = good
            sq = dict(good)
            if d == "2026-10-13":                          # 这天 F024 被换单位搞乱;F011 只有 1 只差一点
                sq["F024"] = round(float(rng.normal()), 2)
            c.execute("INSERT INTO factor_values VALUES (?,?,?,?,NULL)", (i, d, "F011", sq["F011"]))
            c.execute("INSERT INTO factor_values VALUES (?,?,?,?,NULL)", (i, d, "F024", sq["F024"]))
            c.execute("INSERT INTO factor_values_wide VALUES (?,?,?,?, '{}')", (i, d, sq["F011"] + 1, 5.0))
    c.commit()
    c.close()
    return str(db), tech


def test_scan_flags_only_the_broken_day(tmp_path):
    db, tech = _setup(tmp_path)
    c = sqlite3.connect(db)
    r = fr.scan(c, ["F011", "F024"], DAYS[0], DAYS[-1], tech)
    assert r["F011"]["bad"] == [] and r["F011"]["median_corr"] == 1.0
    assert [b[0] for b in r["F024"]["bad"]] == ["2026-10-13"] and r["F024"]["checked"] == 3


def test_apply_backs_up_replaces_and_restore_undoes(tmp_path):
    db, tech = _setup(tmp_path)
    before = sqlite3.connect(db).execute("SELECT * FROM factor_values ORDER BY 1,2,3").fetchall()
    wide_before = sqlite3.connect(db).execute("SELECT * FROM factor_values_wide ORDER BY 1,2").fetchall()
    res = fr.apply(db, [("F024", "2026-10-13"), ("F011", "2026-10-12")], tech, tag="T1")
    assert res["deleted"] == 2 * N and res["inserted"] == 2 * N and res["backup_rows"] == 2 * N
    c = sqlite3.connect(db)
    assert fr.scan(c, ["F024"], DAYS[0], DAYS[-1], tech)["F024"]["bad"] == []
    f011 = dict(c.execute("SELECT stock_id, f011 FROM factor_values_wide WHERE calc_date='2026-10-12'"))
    assert f011[1] == tech["2026-10-12"]["600001"]["F011"]                       # 宽表同步换成新值
    assert c.execute("SELECT COUNT(*) FROM factor_values_wide WHERE f012=5.0").fetchone()[0] == 3 * N  # 别的列不动
    c.close()
    try:
        fr.apply(db, [("F024", "2026-10-13")], tech, tag="T1")
        raise AssertionError("备份表已存在应拒绝")
    except SystemExit as e:
        assert "已存在" in str(e)
    out = fr.restore(db, "T1")
    assert out["restored_keys"] == 2
    c = sqlite3.connect(db)
    assert c.execute("SELECT * FROM factor_values ORDER BY 1,2,3").fetchall() == before
    assert c.execute("SELECT * FROM factor_values_wide ORDER BY 1,2").fetchall() == wide_before


def test_apply_refuses_day_missing_in_factor_tech(tmp_path):
    db, tech = _setup(tmp_path)
    try:
        fr.apply(db, [("F024", "2026-10-15")], tech, tag="T2")
        raise AssertionError("factor_tech 没有那天应拒绝")
    except SystemExit as e:
        assert "没有这些日子" in str(e)
    assert sqlite3.connect(db).execute("SELECT COUNT(*) FROM sqlite_master WHERE name LIKE '%repair_bak%'").fetchone()[0] == 0


def test_merge_check_reads_registry_backup(tmp_path):
    db, _ = _setup(tmp_path)
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE factor_registry_bak_20261210 (factor_id TEXT, name TEXT, category TEXT, formula TEXT)")
    c.execute("INSERT INTO factor_registry_bak_20261210 VALUES ('F016','tech_multi_equal','合成',?)",
              (json.dumps({"method": "equal", "inputs": ["F011", "F024"]}),))
    rows = c.execute("SELECT stock_id, AVG(value) FROM factor_values WHERE date='2026-10-14' GROUP BY stock_id").fetchall()
    import pandas as pd

    avg = pd.Series({s: v for s, v in rows}).round(2)              # 和合成当时一样用 pandas 的 round
    c.executemany("INSERT INTO factor_values VALUES (?, '2026-10-14', 'F016', ?, NULL)",
                  [(int(s), float(v)) for s, v in avg.items()])
    c.commit()
    r = fr.merge_check(c, "F016", "2026-10-14")
    assert r["match_frac"] >= 0.99 and r["n"] == N and r["method"] == "equal"
    assert fr.merge_check(c, "F009", "2026-10-14")["note"]


def test_main_preview_writes_nothing(tmp_path, capsys):
    db, tech = _setup(tmp_path)
    fr.main(["--db", db, "--factors", "F011,F024", "--start", DAYS[0], "--end", DAYS[-1]],
            loader=lambda s, e, f: tech)
    out = capsys.readouterr().out
    assert '"坏日子合计": 1' in out and "预览:未写库" in out
    assert sqlite3.connect(db).execute("SELECT COUNT(*) FROM sqlite_master WHERE name LIKE '%bak%'").fetchone()[0] == 0


def test_guard_stop_conditions():
    from scripts.factor_values_repair import guard
    t = [("F024", "2026-10-13"), ("F024", "2026-10-15"), ("F016", "2026-12-08")]
    assert guard(t, allow={"F024", "F016"}, pin={"F016": {"2026-12-08"}}, max_total=3, max_per_factor=2) == []
    assert guard(t, allow={"F024"}) == ["F016 不在允许替换的因子里"]
    assert guard(t + [("F016", "2026-12-07")], pin={"F016": {"2026-12-08"}})[0].startswith("F016 只允许换")
    assert guard(t, max_total=2) == ["坏日子合计 3 > 2"]
    assert guard(t, max_per_factor=1) == ["F024 有 2 天 > 1"]


def test_merge_gate_drops_unconfirmed(monkeypatch):
    import scripts.factor_values_repair as m
    monkeypatch.setattr(m, "merge_check", lambda c, f, d: {"factor_id": f, "date": d, "match_frac": 0.5})
    keep, notes = m.merge_gate(None, [("F016", "2026-12-08"), ("F024", "2026-10-13")], [("F016", "2026-12-08")])
    assert keep == [("F024", "2026-10-13")] and notes[0]["gate"].startswith("不换")
    monkeypatch.setattr(m, "merge_check", lambda c, f, d: {"match_frac": 0.97})
    keep, _ = m.merge_gate(None, [("F016", "2026-12-08")], [("F016", "2026-12-08")])
    assert keep == [("F016", "2026-12-08")]


def test_replace_all_plan_and_cli(tmp_path, capsys):
    db, tech = _setup(tmp_path)
    c = sqlite3.connect(db)
    for i in range(1, N + 1):                                # F023 定义不同:SQLite 多一天 factor_tech 没有的
        for d in DAYS + ["2026-10-09"]:
            c.execute("INSERT INTO factor_values VALUES (?,?,?,?,NULL)", (i, d, "F023", float(i % 7)))
    c.commit()
    for d in DAYS:
        for k in tech[d]:
            tech[d][k]["F023"] = float(int(k[-3:]) % 11)
    plan = fr.replace_all_plan(c, ["F023"], tech)
    c.close()
    s = plan["summary"]["F023"]
    assert s["sqlite_days"] == 4 and s["replace_days"] == 3 and s["keep_days_no_tech"] == 1
    assert s["median_corr"] is not None and s["median_corr"] < 0.9
    assert sorted(plan["targets"]) == [("F023", d) for d in DAYS]
    loader = lambda start, end, facs: fr.as_frame(tech)
    assert fr.main(["--db", db, "--replace-all", "F023"], loader=loader) == 0
    assert "预览:未写库" in capsys.readouterr().out
    assert sqlite3.connect(db).execute("SELECT COUNT(*) FROM sqlite_master WHERE name LIKE '%repair_bak%'").fetchone()[0] == 0
    assert fr.main(["--db", db, "--replace-all", "F023", "--yes", "--tag", "RA"], loader=loader) == 0
    c = sqlite3.connect(db)
    got = dict(c.execute("SELECT stock_id, value FROM factor_values WHERE factor_id='F023' AND date=?", (DAYS[0],)))
    assert got[5] == 5.0 and got[11] == 0.0                   # 换成 factor_tech 值
    assert c.execute("SELECT value FROM factor_values WHERE factor_id='F023' AND date='2026-10-09' AND stock_id=8").fetchone()[0] == 1.0
    c.close()
    fr.restore(db, "RA")
    assert sqlite3.connect(db).execute(
        "SELECT value FROM factor_values WHERE factor_id='F023' AND date=? AND stock_id=11", (DAYS[0],)).fetchone()[0] == 4.0
