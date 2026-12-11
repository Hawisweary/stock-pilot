"""D29.8 只读 MCP 服务:JSON-RPC 握手、工具列表、调用、错误处理;run_backtest 固定不保存且限天数。"""
import io
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))
import mcp_readonly_server as srv  # noqa: E402


def _rpc(*msgs):
    out = io.StringIO()
    srv.serve(io.StringIO("".join(json.dumps(m) + "\n" for m in msgs)), out)
    return [json.loads(x) for x in out.getvalue().splitlines()]


def test_handshake_and_list():
    r = _rpc({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}},
             {"jsonrpc": "2.0", "method": "notifications/initialized"},
             {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    assert len(r) == 2                                    # 通知不回
    assert r[0]["result"]["protocolVersion"] == "2025-03-26" and "tools" in r[0]["result"]["capabilities"]
    names = {t["name"] for t in r[1]["result"]["tools"]}
    assert {"stock_score", "run_backtest", "portfolio", "data_freshness"} <= names
    assert all(t["inputSchema"]["type"] == "object" for t in r[1]["result"]["tools"])


def test_call_errors_and_unknown(monkeypatch):
    monkeypatch.setitem(srv.TOOLS, "stock_score", (lambda code: (_ for _ in ()).throw(RuntimeError("boom")),
                                                   *srv.TOOLS["stock_score"][1:]))
    r = _rpc({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "stock_score", "arguments": {"code": "1"}}},
             {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "nope"}},
             {"jsonrpc": "2.0", "id": 3, "method": "bogus"})
    assert r[0]["result"]["isError"] and "boom" in r[0]["result"]["content"][0]["text"]
    assert r[1]["error"]["code"] == -32602 and r[2]["error"]["code"] == -32601


def test_run_backtest_never_saves(monkeypatch):
    seen = {}

    def fake_get(path, params=None, timeout=0):
        seen.update(path=path, **(params or {}))
        return {"total_return_pct": 1.0, "monte_carlo": {"band": [1], "paths": 1}, "meta": {"warnings": ["w"]}}

    monkeypatch.setattr(srv, "_get", fake_get)
    out = srv.run_backtest(days=99999)
    assert seen["path"] == "/api/backtest/run" and seen["save"] == "false" and seen["days"] == srv.MAX_BACKTEST_DAYS
    assert "band" not in out["monte_carlo"] and out["warnings"] == ["w"]
