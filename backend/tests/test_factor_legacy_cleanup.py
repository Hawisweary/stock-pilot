"""旧数据收尾脚本:撞号 GP 因子按旧算法认出被覆盖的行(有巧合对照)、各类旧数据处理、备份和恢复。"""
from __future__ import annotations

import importlib.util
import json
import sqlite3
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "factor_legacy_cleanup.py"


def _load():
    spec = importlib.util.spec_from_file_location("factor_legacy_cleanup", SCRIPT)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


@pytest.fixture()
def legacy_db(tmp_path, monkeypatch):
    import config

    db = str(tmp_path / "l.db")
    monkeypatch.setattr(config, "DB_PATH", db)
    rng = np.random.default_rng(0)
    dates = pd.bdate_range("2026-03-02", periods=60).strftime("%Y-%m-%d").tolist()
    codes = [f"{600000 + i}" for i in range(60)]
    c = sqlite3.connect(db)
    c.executescript("""
        CREATE TABLE stocks (id INTEGER PRIMARY KEY, code TEXT, name TEXT, is_active INTEGER DEFAULT 1);
        CREATE TABLE stock_daily_quotes (stock_id INTEGER, trade_date TEXT, close REAL, adj_close REAL,
                                         high REAL, low REAL, volume REAL);
        CREATE TABLE factor_registry (id INTEGER PRIMARY KEY AUTOINCREMENT, factor_id TEXT UNIQUE, name TEXT,
                                      category TEXT, formula TEXT);
        CREATE TABLE factor_values (stock_id INTEGER, date TEXT, factor_id TEXT, value REAL, rank INTEGER,
                                    PRIMARY KEY (stock_id, date, factor_id));
        CREATE TABLE factor_expressions (factor_id TEXT PRIMARY KEY, name TEXT NOT NULL, formula TEXT NOT NULL,
                                         kind TEXT DEFAULT 'timeseries', created_at TEXT);
        CREATE TABLE factor_gp_runs (id INTEGER PRIMARY KEY AUTOINCREMENT, job_id TEXT, status TEXT,
                                     population INTEGER, generations INTEGER, candidates_json TEXT, created_at TEXT);
        CREATE TABLE factor_combinations (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
            factor_ids_json TEXT NOT NULL, weight_method TEXT NOT NULL DEFAULT 'equal', weights_json TEXT,
            output_factor_id TEXT, formula_json TEXT, created_at TEXT, updated_at TEXT);
    """)
    px = 10 * np.exp(np.cumsum(rng.standard_normal((60, 60)) * 0.02, axis=0))
    for i, code in enumerate(codes, 1):
        c.execute("INSERT INTO stocks VALUES (?,?,?,1)", (i, code, code))
        for t, d in enumerate(dates):
            c.execute("INSERT INTO stock_daily_quotes VALUES (?,?,?,?,?,?,?)",
                      (i, d, px[t, i - 1], px[t, i - 1], px[t, i - 1] * 1.01, px[t, i - 1] * 0.99, 1e6))
    d, prev = dates[-1], dates[-2]
    # 内置 F025 的正常值(两天),再让旧 GP 在最后一天覆盖前 30 只
    for i in range(1, 61):
        for day in (prev, d):
            c.execute("INSERT INTO factor_values VALUES (?,?,?,?,NULL)", (i, day, "F025", round(rng.uniform(-1, 1), 2)))
    c.commit()
    from services.factor_gp import eval_panel, load_panel

    panel = load_panel(history_days=80, end=d, engine="sqlite")
    gp_vals = eval_panel("Std($adj_close, 5) / Mean($adj_close, 5)", panel).loc[d]
    for i, code in enumerate(codes[:30], 1):
        c.execute("UPDATE factor_values SET value=? WHERE stock_id=? AND date=? AND factor_id='F025'",
                  (round(float(gp_vals[code]), 2), i, d))
    c.executemany("INSERT INTO factor_registry (factor_id, name, category, formula) VALUES (?,?,?,?)", [
        ("F025", "gp_1", "表达式", "Std($adj_close, 5) / Mean($adj_close, 5)"),
        ("F905", "gp_2", "表达式", "Mean($adj_close, 5)"),
        ("F910", "my_delta", "表达式", "Delta($adj_close, 5)"),
        ("F920", "tech_multi_equal", "合成", json.dumps({"method": "equal"})),
        ("F921", "tech_multi_ic_ir", "合成", json.dumps({"method": "ic_ir", "standardize": "cross_section_zscore"})),
        ("F930", "combo", "合成", "combo#1"),
    ])
    c.executemany("INSERT INTO factor_expressions VALUES (?,?,?,?,?)", [
        ("F025", "gp_1", "Std($adj_close, 5) / Mean($adj_close, 5)", "timeseries", f"{d} 10:00:00"),
        ("F905", "gp_2", "Mean($adj_close, 5)", "timeseries", f"{d} 10:00:00"),
        ("F910", "my_delta", "Delta($adj_close, 5)", "timeseries", f"{d} 11:00:00"),
    ])
    c.execute("INSERT INTO factor_gp_runs (status, candidates_json, created_at) VALUES ('done', ?, ?)",
              (json.dumps([{"factor_id": "F025", "mean_ic": -999}, {"factor_id": "F905", "mean_ic": -999}]),
               f"{d} 10:00:00"))
    c.execute("INSERT INTO factor_combinations (name, factor_ids_json, weight_method, output_factor_id, formula_json) "
              "VALUES ('combo', '[\"F010\",\"F011\"]', 'equal', 'F930', '{}')")
    for fid in ("F905", "F910", "F920", "F921", "F930"):
        c.executemany("INSERT INTO factor_values VALUES (?,?,?,?,NULL)", [(i, d, fid, 1.0) for i in range(1, 11)])
    c.commit()
    c.close()
    return db, d


def test_plan_detects_and_apply_restore(legacy_db, tmp_path, monkeypatch):
    db, d = legacy_db
    m = _load()
    monkeypatch.setattr(m, "BACKUP_DIR", tmp_path / "bak")
    c = sqlite3.connect(db)
    p = m.plan(c)
    before = {t: c.execute(f"SELECT * FROM {t} ORDER BY 1, 2, 3").fetchall()
              for t in ("factor_values", "factor_registry", "factor_expressions", "factor_combinations")}
    c.close()
    col = {it["factor_id"]: it for it in p["collided_expr"]}
    assert set(col) == {"F025"}
    chk = col["F025"]["match_check"]
    assert chk[d]["match"] >= 30 and col["F025"]["overwritten"] == {d: chk[d]["match"]}   # 被覆盖的 30 只认出来
    assert all(v["match"] < 20 for k, v in chk.items() if k != d)                             # 前一天只有巧合匹配
    assert [it["factor_id"] for it in p["old_gp_drop"]] == ["F905"]
    assert [it["factor_id"] for it in p["lookahead_expr"]] == ["F910"]
    assert [it["factor_id"] for it in p["old_merged"]] == ["F920"]                  # F921 已是新口径,不动
    assert [it["combination_id"] for it in p["old_combos"]] == [1]

    # factor_tech 给被覆盖的行一个"正确值";重算函数换成记录调用
    monkeypatch.setattr(m, "_factor_tech_rows",
                        lambda fid, dates, cts, lib=None: [(sid, dd, fid, 0.5) for dd in dates for sid in range(1, 61)])
    calls = []
    monkeypatch.setattr("services.factor_expression.compute_expression",
                        lambda f, n, factor_id=None: calls.append(("expr", factor_id)) or {"computed": 0})
    monkeypatch.setattr("services.factor_combinations.materialize_combination",
                        lambda cid: calls.append(("combo", cid)) or {"output_factor_id": "F931"})
    r = m.apply(db, p, tag="T1")
    assert calls == [("expr", "F910"), ("combo", 1)]
    c = sqlite3.connect(db)
    assert c.execute("SELECT name, category FROM factor_registry WHERE factor_id='F025'").fetchone() == ("pv_corr_20d", "量价")
    assert c.execute("SELECT COUNT(*) FROM factor_expressions WHERE factor_id IN ('F025','F905')").fetchone()[0] == 0
    assert c.execute("SELECT COUNT(*) FROM factor_registry WHERE factor_id='F905'").fetchone()[0] == 0
    n_rows = r["collided_expr"]["F025"]["rows_deleted"]
    assert c.execute("SELECT COUNT(*) FROM factor_values WHERE factor_id='F025' AND date=? AND value=0.5",
                     (d,)).fetchone()[0] == n_rows                                   # 只换被覆盖的那些行
    for fid in ("F905", "F910", "F920"):
        assert c.execute("SELECT COUNT(*) FROM factor_values WHERE factor_id=?", (fid,)).fetchone()[0] == 0
    assert c.execute("SELECT COUNT(*) FROM factor_values WHERE factor_id='F921'").fetchone()[0] == 10
    c.close()
    with pytest.raises(SystemExit):                                                   # 同一天不能再写一次
        m.apply(db, p, tag="T1")

    m.restore(db, "T1")
    c = sqlite3.connect(db)
    after = {t: c.execute(f"SELECT * FROM {t} ORDER BY 1, 2, 3").fetchall() for t in before}
    assert after == before
