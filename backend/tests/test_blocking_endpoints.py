"""接口写成 async def 却没有 await = 在事件循环里直接跑,查询几十秒整个后端都卡住。只读接口必须是普通 def(FastAPI 放进线程池)。"""
import ast
from pathlib import Path

API = Path(__file__).resolve().parents[1]
VERBS = {"get", "post", "put", "delete", "patch"}
WRITE_LEFT = 95                                       # 还没改的写接口,只许减少


def _own(fn):
    todo = list(fn.body)
    while todo:
        x = todo.pop()
        yield x
        if not isinstance(x, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            todo += ast.iter_child_nodes(x)


def blocking():
    for p in [*sorted((API / "api").glob("**/*.py")), API / "app.py"]:
        for fn in ast.walk(ast.parse(p.read_text(encoding="utf-8"))):
            if not isinstance(fn, ast.AsyncFunctionDef):
                continue
            verb = [d.func.attr for d in fn.decorator_list if isinstance(d, ast.Call) and isinstance(d.func, ast.Attribute) and d.func.attr in VERBS]
            if verb and not any(isinstance(x, (ast.Await, ast.AsyncFor, ast.AsyncWith)) for x in _own(fn)):
                yield verb[0], f"{p.name}:{fn.lineno} {fn.name}"


def test_read_endpoints_do_not_block():
    assert [w for v, w in blocking() if v == "get"] == []


def test_write_endpoints_only_shrink():
    assert len([w for v, w in blocking() if v != "get"]) <= WRITE_LEFT


WRITERS = {"sync_forecast", "sync_regime", "persist_v5_score", "compute_policy_score"}


def test_read_endpoints_do_not_write():
    """打开页面不许改库:写库的函数只能由 POST 或定时任务调用。"""
    bad = []
    for p in sorted((API / "api").glob("**/*.py")):
        for fn in ast.walk(ast.parse(p.read_text(encoding="utf-8"))):
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if any(isinstance(d, ast.Call) and isinstance(d.func, ast.Attribute) and d.func.attr == "get" for d in fn.decorator_list):
                calls = {c.func.id: c for c in ast.walk(fn) if isinstance(c, ast.Call) and isinstance(c.func, ast.Name)}
                bad += [f"{p.name} {fn.name} {w}" for w in WRITERS & set(calls)]
                v5 = calls.get("get_stock_v5_score")
                if v5 and not any(k.arg == "persist" and getattr(k.value, "value", True) is False for k in v5.keywords):
                    bad.append(f"{p.name} {fn.name} 会写回评分")
    assert bad == []


def test_v5_score_without_persist(monkeypatch):
    from services import v5_scorer as v

    monkeypatch.setattr(v, "compute_stock_v5_tiers", lambda sid: {"stock_id": sid, "composite_v5": 50.0, "market_regime": "oscillation"})
    monkeypatch.setattr(v, "persist_v5_score", lambda *a, **k: (_ for _ in ()).throw(AssertionError("写库了")))
    assert v.get_stock_v5_score(1, persist=False)["composite_v5"] == 50.0
