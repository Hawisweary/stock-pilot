"""P7:回测自动存历史 —— 四种类型、复现信息、保留上限、旧表兼容。"""
import json
import os
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from services import backtest_engine as be


def test_save_list_detail_and_types(tmp_path):
    db = str(tmp_path / "a.db")
    meta = {"git_commit": "abc1234", "research_engine": "arctic"}
    r1 = be.save_backtest_run({"strategy": "momentum", "days": 60},
                              {"total_return_pct": 3.2, "sharpe": 1.1, "trades": [1, 2],
                               "daily_values": [{"date": "2026-01-02", "value": 1.0}]}, meta=meta, db_path=db)
    be.save_backtest_run({"strategy": "composite"}, {"avg_return": -1.5, "sharpe": 0.4, "window_results": []},
                         run_type="rolling", meta=meta, db_path=db)
    be.save_backtest_run({"strategy": "composite"}, {"best": {"total_return_pct": 5.0, "sharpe": 2.0}},
                         run_type="scan", meta=meta, db_path=db)
    be.save_backtest_run({"strategy": "composite"}, {"test_return_pct": -2.0, "test_sharpe": -0.3},
                         run_type="walkforward", meta=meta, db_path=db)
    runs = be.list_backtest_runs(10, db_path=db)["runs"]
    assert [(r["run_type"], r["total_return_pct"], r["sharpe"]) for r in runs] == [
        ("walkforward", -2.0, -0.3), ("scan", 5.0, 2.0), ("rolling", -1.5, 0.4), ("single", 3.2, 1.1)]
    d = be.get_backtest_run(r1["id"], db_path=db)
    assert d["meta"] == meta and d["params"]["strategy"] == "momentum"
    assert "trades" not in d["result"] and d["result"]["daily_values"][0]["value"] == 1.0  # 不存逐笔,留净值
    assert "error" in be.get_backtest_run(999, db_path=db)


def test_retention_and_old_table(tmp_path, monkeypatch):
    db = str(tmp_path / "b.db")
    c = sqlite3.connect(db)  # 旧表:没有 run_type / meta_json
    c.execute("CREATE TABLE backtest_runs (id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT NOT NULL, "
              "params_json TEXT NOT NULL, result_json TEXT NOT NULL)")
    c.execute("INSERT INTO backtest_runs (created_at, params_json, result_json) VALUES ('2026-01-01', ?, ?)",
              (json.dumps({"strategy": "old"}), json.dumps({"total_return_pct": 1.0, "sharpe": 0.5})))
    c.commit(); c.close()
    runs = be.list_backtest_runs(10, db_path=db)["runs"]
    assert runs[0]["run_type"] == "single" and runs[0]["strategy"] == "old"
    assert be.get_backtest_run(runs[0]["id"], db_path=db)["meta"] is None
    monkeypatch.setattr(be, "BACKTEST_RUNS_KEEP", 3)
    for i in range(5):
        be.save_backtest_run({"i": i}, {"total_return_pct": i}, meta={}, db_path=db)
    ids = [r["id"] for r in be.list_backtest_runs(10, db_path=db)["runs"]]
    assert len(ids) == 3 and ids == sorted(ids, reverse=True) and ids[0] == 6


def test_meta_has_reproduction_fields():
    m = be.backtest_run_meta()
    assert {"git_commit", "research_engine", "factor_engine", "live_engine", "include_delisted",
            "ic_entry_lag", "arctic_daily_last"} <= set(m)
