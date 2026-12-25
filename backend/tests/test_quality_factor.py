"""F032 质量合成因子:写库(排名、重算、太少不写、编号被占)、缺哪天补哪天、每日步骤的结果和报错。"""
import json
import sqlite3
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from services import quality_factor as qf  # noqa: E402

DAYS = ["2026-12-21", "2026-12-22", "2026-12-23"]


def _db():
    c = sqlite3.connect(":memory:")
    c.executescript("""CREATE TABLE factor_registry (id INTEGER PRIMARY KEY, factor_id TEXT UNIQUE, name TEXT, category TEXT, formula TEXT);
        CREATE TABLE factor_values (stock_id INTEGER, date TEXT, factor_id TEXT, value REAL, rank INTEGER, PRIMARY KEY (stock_id, date, factor_id));
        CREATE TABLE stocks (id INTEGER PRIMARY KEY, code TEXT, is_active INTEGER);
        CREATE TABLE stock_daily_quotes (stock_id INTEGER, trade_date TEXT, close REAL);""")
    c.executemany("INSERT INTO stocks VALUES (?,?,?)", [(1, "000001", 1), (2, "000002", 1), (3, "000003", 1), (4, "000004", 0)])
    c.executemany("INSERT INTO stock_daily_quotes VALUES (1,?,10)", [(d,) for d in DAYS])
    return c


def test_write_rank_redo_and_thin():
    c, nan = _db(), np.nan
    p = pd.DataFrame([[0.12346, -1.0, 2.0, 9.0], [1.0, nan, nan, nan]], index=DAYS[:2], columns=["000001", "000002", "000003", "000004"])
    r = qf.write(c, p, min_rows=2)
    assert r["days"] == 1 and r["rows"] == 3 and r["thin"] == [DAYS[1]]                  # 停用的股票不写;第二天只有 1 只,不写
    assert c.execute("SELECT stock_id, value, rank FROM factor_values ORDER BY rank").fetchall() == [(3, 2.0, 1), (1, 0.1235, 2), (2, -1.0, 3)]
    qf.write(c, p.iloc[:1].assign(**{"000003": nan}), min_rows=2)                        # 重算:退出股票池的不留旧值
    assert [x[0] for x in c.execute("SELECT stock_id FROM factor_values ORDER BY stock_id")] == [1, 2]


def test_refuses_when_id_taken():
    c = _db()
    c.execute("INSERT INTO factor_registry (factor_id, name) VALUES ('F032', 'tech_multi_ic_ir')")
    with pytest.raises(RuntimeError, match="占用"):
        qf.write(c, pd.DataFrame([[1.0]], index=DAYS[:1], columns=["000001"]), min_rows=1)


def test_pending_fills_gaps_only():
    import quality_factor_daily as q

    c = _db()
    c.execute("INSERT INTO factor_values VALUES (1, ?, 'F032', 1, 1)", (DAYS[1],))
    assert q.pending(c, 5, DAYS[2]) == [DAYS[0], DAYS[2]]
    assert q.pending(c, 5, DAYS[1]) == [DAYS[0]] and q.pending(c, 2, DAYS[2], redo=True) == DAYS[1:]


def test_registered_and_base_kind():
    from services.factor_factory import BUILTIN_FACTORS
    from services.factor_ids import factor_kind

    row = {f[0]: f for f in BUILTIN_FACTORS}[qf.FACTOR_ID]
    assert row[1] == qf.NAME and factor_kind(row[0], row[2]) == "base"


def test_daily_step(monkeypatch):
    import subprocess

    from services import scheduler

    res = SimpleNamespace(returncode=0, stdout=json.dumps({"days": 1, "rows": 4021}) + "\n", stderr="")
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: res)
    assert scheduler._quality_factor_daily() == "补1天/4021行"
    res.returncode, res.stderr = 1, "2026-12-23 没算出来"
    with pytest.raises(RuntimeError, match="没算出来"):
        scheduler._quality_factor_daily()
