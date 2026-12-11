"""研究结论登记表:每条字段齐全、取值合法;接口按结论排序。"""
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.research_findings import router
from services import research_registry as rr

REQ = {"id", "area", "title", "question", "verdict", "use", "host", "t", "numbers", "note", "date", "source", "page"}


def test_entries_valid():
    ids = set()
    for f in rr.FINDINGS:
        assert REQ <= set(f), f["id"]
        assert f["id"] not in ids, f"重复 id {f['id']}"
        ids.add(f["id"])
        assert f["verdict"] in rr.VERDICTS and f["use"] in rr.USES and f["area"] in rr.AREAS, f["id"]
        for p in f["t"]:
            assert p["kind"] in rr.T_KINDS and isinstance(p["v"], (int, float)), f["id"]
        assert f["page"] is None or f["page"].startswith("/"), f["id"]
        assert f["source"], f["id"]


def test_pass_rule_consistent():
    # 标“通过”且有验证段的,验证段 |t| 必须过门槛且和发现段同向
    for f in rr.FINDINGS:
        d = [p["v"] for p in f["t"] if p["kind"] == "disc"]
        v = [p["v"] for p in f["t"] if p["kind"] == "val"]
        if f["verdict"] == "通过" and d and v:
            assert abs(v[0]) > 1.645 and d[0] * v[0] > 0, f["id"]


def test_endpoint():
    app = FastAPI()
    app.include_router(router)
    c = TestClient(app)
    r = c.get("/api/research/findings").json()
    assert r["total"] == len(rr.FINDINGS) == sum(r["counts"].values())
    vs = [f["verdict"] for f in r["findings"]]
    assert vs == sorted(vs, key=rr.VERDICTS.index)
    only = c.get("/api/research/findings", params={"area": "跨资产"}).json()["findings"]
    assert only and all(f["area"] == "跨资产" for f in only)
