"""scripts/reevaluate_recommendation_outcomes.py:按当前引擎重评推荐监控已评估的行(临时库,不跑真实回测)"""
from __future__ import annotations

import importlib.util
import sqlite3
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "reevaluate_recommendation_outcomes.py"


def _load_script():
    spec = importlib.util.spec_from_file_location("reeval_script", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _make_db(path: str) -> None:
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE strategy_recommendation_outcomes (
            trade_date TEXT NOT NULL, horizon_days INTEGER NOT NULL, regime_bucket TEXT,
            primary_strategy TEXT NOT NULL, confidence REAL, strategy_return_pct REAL,
            benchmark_return_pct REAL, excess_return_pct REAL, hit INTEGER, evaluated_at TEXT,
            matrix_as_of TEXT, updated_at TEXT NOT NULL DEFAULT (datetime('now')),
            PRIMARY KEY (trade_date, horizon_days));
        """
    )
    rows = [
        # 已评估:旧引擎说跑赢(hit=1),新引擎会跑输
        ("2026-01-05", 2, "momentum", 5.0, 1.0, 4.0, 1, "2026-01-10"),
        # 已评估:新引擎交易日不够,算不出 → 清回未评估
        ("2026-01-08", 5, "momentum", 3.0, 1.0, 2.0, 1, "2026-01-20"),
        # 已评估:回测失败的策略 → 清回未评估
        ("2026-01-05", 5, "broken", 3.0, 1.0, 2.0, 1, "2026-01-20"),
        # 未评估:不动
        ("2026-01-09", 2, "momentum", None, None, None, None, None),
    ]
    conn.executemany(
        """INSERT INTO strategy_recommendation_outcomes
           (trade_date, horizon_days, primary_strategy, strategy_return_pct, benchmark_return_pct,
            excess_return_pct, hit, evaluated_at) VALUES (?,?,?,?,?,?,?,?)""",
        rows,
    )
    conn.commit()
    conn.close()


def _cache():
    # momentum:推荐日之后每天 -1%;broken 回测失败(不在 cache 里)
    return {"momentum": {"2026-01-05": 0.0, "2026-01-06": -0.01, "2026-01-07": -0.01, "2026-01-08": -0.01,
                         "2026-01-09": -0.01}}


@pytest.fixture
def setup(tmp_path, monkeypatch):
    db = str(tmp_path / "rec.db")
    _make_db(db)
    mod = _load_script()
    # broken 也"回测成功"但没有那几天的数据 → 算不出
    monkeypatch.setattr(mod, "_load_strategy_return_cache", lambda **kw: {**_cache(), "broken": {}})
    return mod, db


def _rows(db):
    conn = sqlite3.connect(db)
    out = {(r[0], r[1]): r[2:] for r in conn.execute(
        "SELECT trade_date, horizon_days, primary_strategy, strategy_return_pct, benchmark_return_pct,"
        " excess_return_pct, hit, evaluated_at FROM strategy_recommendation_outcomes")}
    conn.close()
    return out


def test_dry_run_does_not_write(setup, monkeypatch, capsys):
    mod, db = setup
    before = _rows(db)
    monkeypatch.setattr(sys, "argv", ["x", "--dry-run", "--db", db])
    mod.main()
    assert _rows(db) == before
    out = capsys.readouterr().out
    assert "dry-run" in out and "命中率_新" in out


def test_write_backs_up_and_reevaluates(setup, monkeypatch):
    mod, db = setup
    before = _rows(db)
    monkeypatch.setattr(sys, "argv", ["x", "--db", db])
    mod.main()
    after = _rows(db)

    # 2 个交易日各 -1%:-1.99%,基准沿用 1.0 → 超额 -2.99,没跑赢
    s, sr, br, ex, hit, ev = after[("2026-01-05", 2)]
    assert sr == pytest.approx(-1.99) and br == 1.0 and ex == pytest.approx(-2.99) and hit == 0 and ev
    # 算不出的两行(交易日不够 / 没有数据)清回未评估,基准保留
    for key in [("2026-01-08", 5), ("2026-01-05", 5)]:
        s, sr, br, ex, hit, ev = after[key]
        assert sr is None and ex is None and hit is None and ev is None and br == 1.0
    # 原来就未评估的行不动
    assert after[("2026-01-09", 2)] == before[("2026-01-09", 2)]

    conn = sqlite3.connect(db)
    bak = [t[0] for t in conn.execute("SELECT name FROM sqlite_master WHERE name LIKE 'strategy_recommendation_outcomes_bak_%'")]
    assert len(bak) == 1
    assert conn.execute(f"SELECT COUNT(*) FROM {bak[0]}").fetchone()[0] == 4
    assert conn.execute(f"SELECT hit FROM {bak[0]} WHERE trade_date='2026-01-05' AND horizon_days=2").fetchone()[0] == 1
    conn.close()

    # 第二次运行:备份表已存在 → 停下,不覆盖
    with pytest.raises(SystemExit):
        mod.main()


def test_failed_backtest_strategy_aborts_without_writing(setup, monkeypatch):
    mod, db = setup
    monkeypatch.setattr(mod, "_load_strategy_return_cache", lambda **kw: _cache())  # broken 回测失败
    before = _rows(db)
    monkeypatch.setattr(sys, "argv", ["x", "--db", db])
    with pytest.raises(SystemExit):
        mod.main()
    assert _rows(db) == before
    conn = sqlite3.connect(db)
    assert not conn.execute("SELECT 1 FROM sqlite_master WHERE name LIKE '%_bak_%'").fetchone()
    conn.close()
