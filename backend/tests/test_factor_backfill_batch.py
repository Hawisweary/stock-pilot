"""评分因子回填(F001-F008)批量化:结果与逐行检查 / 逐值提交的老写法相同。不联网,只用临时库。

12/3 主机每日任务超时(P15):回填每天把全部历史评分重写两遍,宽表每写一个值都建表 + commit,
F002 每行还要开 3 次连接。改成复用连接、分批提交后,写进 factor_values / factor_values_wide 的内容必须不变。
"""
from __future__ import annotations

import os
import sqlite3
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import config  # noqa: E402
from services import factor_factory as ff  # noqa: E402
from services import factor_quality as fq  # noqa: E402
from services import factor_values_wide as fvw  # noqa: E402
from services import financial_calendar as fc  # noqa: E402

COLS = ["composite_score", "fundamental_score", "technical_score", "sentiment_score",
        "capital_score", "policy_score", "mood_score", "val_score"]


def _make_db(path: str) -> None:
    conn = sqlite3.connect(path)
    conn.execute(f"""CREATE TABLE comprehensive_scores (stock_id INTEGER, calc_date TEXT,
                     {', '.join(c + ' REAL' for c in COLS)})""")
    rows = []
    for sid in (1, 2, 3):
        for d in ("2026-03-30", "2026-04-15", "2026-05-06"):
            v = [50.0 + sid, 60.0 + sid, None if sid == 3 else 40.0, 30.0, 20.0, 10.0, 5.0, 1.234]
            rows.append((sid, d, *v))
    conn.executemany(f"INSERT INTO comprehensive_scores VALUES ({','.join('?' * 10)})", rows)
    fc.ensure_tables(conn)
    cols = [r[1] for r in conn.execute("PRAGMA table_info(financial_calendar)")]
    # 股票 1:一季报 4/28 才披露 → 4/15 的 F002 有未来函数(要丢);股票 2:3/20 披露 → 都有效;股票 3:没有日历
    base = {c: None for c in cols}
    for sid, disc in ((1, "2026-04-28"), (2, "2026-03-20")):
        r = dict(base, stock_id=sid, period_end_date="2026-03-31", disclosure_date=disc)
        if "report_type" in r:
            r["report_type"] = "Q1"
        keys = [k for k, v in r.items() if v is not None]
        conn.execute(f"INSERT INTO financial_calendar ({','.join(keys)}) VALUES ({','.join('?' * len(keys))})",
                     [r[k] for k in keys])
    conn.commit()
    conn.close()


def _old_backfill(conn) -> int:
    """12/3 之前的写法:F002 逐行用 filter_fundamental_for_backfill / is_factor_value_valid(各自开连接)。"""
    fid_map = dict(zip(COLS, ["F001", "F002", "F003", "F004", "F005", "F006", "F007", "F008"]))
    count = 0
    rows = conn.execute(f"SELECT stock_id, calc_date, {', '.join(COLS)} FROM comprehensive_scores "
                        "ORDER BY calc_date").fetchall()
    for row in rows:
        sid, dt = row[0], row[1]
        for i, col in enumerate(COLS):
            val = row[i + 2]
            if val is None:
                continue
            fid = fid_map[col]
            qf = None
            if fid == "F002":
                filtered = fq.filter_fundamental_for_backfill(sid, dt, float(val))
                if filtered is None:
                    continue
                val = filtered
                _, qf = fq.is_factor_value_valid("F002", sid, dt)
            ff._upsert_factor(conn, sid, dt, fid, float(val), qf)
            count += 1
    return count


def _dump(path: str):
    conn = sqlite3.connect(path)
    eav = conn.execute("SELECT stock_id, date, factor_id, value FROM factor_values ORDER BY 1, 2, 3").fetchall()
    wide = conn.execute("SELECT * FROM factor_values_wide ORDER BY stock_id, calc_date").fetchall()
    conn.close()
    # 去掉 updated_at(写入时间)
    wide = [tuple(v for j, v in enumerate(r) if j != len(r) - 1) for r in wide]
    return eav, wide


@pytest.fixture
def two_dbs(tmp_path, monkeypatch):
    paths = []
    for name in ("old.db", "new.db"):
        p = str(tmp_path / name)
        _make_db(p)
        paths.append(p)
    return paths


def _run(path, fn, monkeypatch):
    for mod in (config, ff, fc, fvw):
        monkeypatch.setattr(mod, "DB_PATH", path, raising=False)
    conn = ff.init_factor_store()
    n = fn(conn)
    conn.commit()
    conn.close()
    return n


def test_backfill_same_as_old(two_dbs, monkeypatch):
    old_p, new_p = two_dbs
    n_old = _run(old_p, _old_backfill, monkeypatch)
    n_new = _run(new_p, lambda c: ff._backfill_score_factors(c, commit_every=2), monkeypatch)
    assert n_old == n_new
    eav_old, wide_old = _dump(old_p)
    eav_new, wide_new = _dump(new_p)
    assert eav_old == eav_new and wide_old == wide_new
    # 有未来函数的那格确实被丢了,没日历的打了 unknown_calendar
    assert (1, "2026-04-15", "F002") not in {r[:3] for r in eav_new}
    assert (2, "2026-04-15", "F002") in {r[:3] for r in eav_new}
    flags = {(r[0], r[1]): r[-1] for r in wide_new}
    assert "unknown_calendar" in flags[(3, "2026-04-15")]


def test_wide_upsert_does_not_commit(tmp_path, monkeypatch):
    """宽表写入不再顺手 commit:调用方 rollback 就该什么都没写。"""
    p = str(tmp_path / "x.db")
    conn = sqlite3.connect(p)
    fvw.ensure_tables(conn)
    fvw.upsert_wide_factor(conn, 1, "2026-01-02", "F001", 1.0)
    fvw.upsert_wide_row(conn, 2, "2026-01-02", {"F003": 2.0})
    conn.rollback()
    assert conn.execute("SELECT COUNT(*) FROM factor_values_wide").fetchone()[0] == 0
    # 表不在时照样会建
    conn2 = sqlite3.connect(str(tmp_path / "y.db"))
    fvw.upsert_wide_factor(conn2, 1, "2026-01-02", "F001", 1.0)
    conn2.commit()
    assert conn2.execute("SELECT f001 FROM factor_values_wide").fetchone()[0] == 1.0
