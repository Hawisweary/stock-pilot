"""实验记录快照:/qlib 页读的那份 JSON 结构完整、和说明对得上;导出脚本取最后一版、最后一次。"""
import json
import sqlite3

import pytest

from scripts import export_experiments as ex
from services.experiment_log import PATH, load


def test_snapshot_is_complete():
    d = load()
    assert {e["id"] for e in d["experiments"]} == set(ex.META)
    for e in d["experiments"]:
        assert e["outcome"] in ("通过", "部分通过", "没通过", "只测量") and 0 < len(e["variants"]) <= e["tried"]
        n = sum(v["passed"] for v in e["variants"])
        assert (n > 0) == (e["outcome"] not in ("没通过", "只测量")), e["id"]           # 说明里的结论要和账本的判定一致
        for v in e["variants"]:
            assert set(v["values"]) == {w["key"] for w in e["views"]}
            assert all(len(x) == 2 for x in v["values"].values())
        assert e["periods"]["valid"][1] < d["final_from"]               # 没有哪个实验看过最终检验段
    assert d["final_uses"] == 0
    assert all(len(s["excess_ann_pct"]) == 10 for s in d["baseline"]["deciles"].values())
    assert len(PATH.read_bytes()) < 100_000


def test_api():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from api.research_findings import router
    app = FastAPI()
    app.include_router(router)
    r = TestClient(app).get("/api/research/experiments")
    assert r.status_code == 200 and r.json()["totals"]["experiments"] == len(ex.META)


def _ledger(root, metas):
    c = sqlite3.connect(root / "ledger.db")
    c.execute("CREATE TABLE specs (experiment, version, spec_hash, spec_json, registered_at)")
    c.execute("CREATE TABLE trials (id INTEGER PRIMARY KEY, run_id, experiment, version, variant, segment, metrics_json, conclusion, created_at)")
    c.execute("CREATE TABLE final_uses (experiment)")
    spec = {"question": "q", "primary_metric": "net_excess_t", "rule": {},
            "periods": {"train": ["2019-01-01", "2023-06-30"], "valid": ["2023-07-01", "2025-06-30"], "final": ["2025-07-01", None]}}
    for name in metas:
        for ver in (1, 2):
            c.execute("INSERT INTO specs VALUES (?,?,?,?,?)", (name, ver, "h", json.dumps(spec), "2026-12-01"))
        for ver, run, t in ((1, "r1", 9.0), (2, "r2", 5.0), (2, "r3", 1.0)):
            (root / "runs" / run).mkdir(parents=True, exist_ok=True)
            (root / "runs" / run / "result.json").write_text(json.dumps({"verdict": {"前50": {"pass": t > 2}}}))
            (root / "runs" / run / "deciles.json").write_text("{}")
            for seg in ("train", "valid"):
                m = {"net_excess_t": t, "net_excess_ann_pct": t, "by_start_min": 0, "by_start_max": 1, "turnover": 1, "ic": 0}
                c.execute("INSERT INTO trials (run_id,experiment,version,variant,segment,metrics_json,created_at) VALUES (?,?,?,?,?,?,?)",
                          (run, name, ver, "前50", seg, json.dumps(m), "2026-12-02"))
    c.commit()
    c.close()


def test_build_takes_last_version_and_last_run(tmp_path):
    _ledger(tmp_path, ["alpha158_lgb"])
    e = ex.build(tmp_path)["experiments"][0]
    assert e["version"] == 2 and len(e["variants"]) == 1
    assert e["variants"][0] == {"name": "预测最好的前 50 只", "passed": False, "values": {"t": [1.0, 1.0], "excess": [1.0, 1.0]}}


def test_build_refuses_experiment_without_words(tmp_path):
    _ledger(tmp_path, ["alpha158_lgb", "brand_new"])
    with pytest.raises(SystemExit, match="brand_new"):
        ex.build(tmp_path)
