#!/usr/bin/env python3
"""D29.8 只读 MCP 服务(stdio):在 Claude 里直接查评分、因子 IC、回测、组合、数据新鲜度。

- 不写库、不调用 LLM。评分直接读库(connect_db(ro=True),query_only);其余调本机后端已有的 GET 接口(带缓存)。
- 跑回测固定 save=false,天数上限 MAX_BACKTEST_DAYS。
- 没用 `mcp` SDK(运行环境里没装,装要下载):MCP stdio 传输就是一行一个 JSON-RPC 2.0 消息,这里只实现
  initialize / ping / tools/list / tools/call 四个方法,够客户端用。以后装了 SDK 可以换掉,工具定义不变。

在 Claude Code 里注册(开发机):
  claude mcp add stock-pilot -- /path/to/venv-quant/bin/python /path/to/backend/scripts/mcp_readonly_server.py
主机上的真实数据:经 SSH 调主机上的同一个脚本(数据不出本机和主机),例如
  claude mcp add stock-pilot-host -- ssh -4 -i ~/.ssh/<key> -o IdentitiesOnly=yes <user>@<host> \\
      /path/on/host/venv-quant/bin/python /path/on/host/backend/scripts/mcp_readonly_server.py
环境变量 AFR_MCP_API(默认 http://127.0.0.1:8800)指后端地址。
"""
from __future__ import annotations

import json
import os
import sys
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

SERVER_INFO = {"name": "stock-pilot-readonly", "version": "0.1.0"}
DEFAULT_PROTOCOL = "2025-06-18"
API = os.environ.get("AFR_MCP_API", "http://127.0.0.1:8800").rstrip("/")
MAX_BACKTEST_DAYS = 750
DIMS = ("fundamental_score", "technical_score", "sentiment_score", "capital_score", "policy_score", "mood_score",
        "val_score", "quality_score", "industry_score", "market_env_score")


# ── 数据访问 ──
def _get(path: str, params: dict | None = None, timeout: float = 120) -> object:
    q = {k: v for k, v in (params or {}).items() if v is not None}
    url = f"{API}{path}" + (f"?{urllib.parse.urlencode(q)}" if q else "")
    with urllib.request.urlopen(urllib.request.Request(url, method="GET"), timeout=timeout) as r:  # noqa: S310 本机地址
        return json.loads(r.read().decode("utf-8"))


def _db():
    from db_util import connect_db

    return connect_db(ro=True)


def _score_row(r) -> dict:
    d = {k: r[k] for k in ("code", "name", "industry_sw", "calc_date", "score", "veto_status")}
    d["dims"] = {k: r[k] for k in DIMS}
    return d


# ── 工具 ──
def stock_score(code: str) -> dict:
    conn = _db()
    try:
        r = conn.execute("SELECT * FROM v_stock_scores WHERE code = ?", (str(code).strip()[:6],)).fetchone()
    finally:
        conn.close()
    return _score_row(r) if r else {"error": f"没有 {code} 的评分"}


def top_scores(n: int = 20, industry: str | None = None) -> dict:
    n = max(1, min(int(n), 200))
    sql = "SELECT * FROM v_stock_scores WHERE score IS NOT NULL AND is_active = 1"
    args: list = []
    if industry:
        sql += " AND industry_sw = ?"
        args.append(industry)
    sql += " ORDER BY score DESC LIMIT ?"
    args.append(n)
    conn = _db()
    try:
        rows = conn.execute(sql, args).fetchall()
    finally:
        conn.close()
    return {"count": len(rows), "rows": [_score_row(r) for r in rows]}


def factor_ic(forward_days: int = 20, period: int = 60) -> object:
    return _get("/api/strategy/factor-ic", {"forward_days": forward_days, "period": period}, timeout=300)


def backtest_history(limit: int = 10) -> object:
    data = _get("/api/backtest/history", {"limit": max(1, min(int(limit), 50))})
    runs = data.get("runs", []) if isinstance(data, dict) else []
    keep = ("total_return_pct", "annualized_return_pct", "sharpe", "max_drawdown_pct", "excess_return_pct", "trade_count")
    return {"runs": [{"id": r.get("id"), "created_at": r.get("created_at"), "run_type": r.get("run_type"),
                      "params": r.get("params"), **{k: (r.get("result") or r).get(k) for k in keep}} for r in runs]}


def run_backtest(strategy: str = "composite", days: int = 250, top_n: int = 10, min_score: float = 50,
                 rebalance: str = "weekly", initial_cash: float = 100_000, universe: str = "all") -> dict:
    days = max(20, min(int(days), MAX_BACKTEST_DAYS))
    r = _get("/api/backtest/run", {"strategy": strategy, "days": days, "top_n": top_n, "min_score": min_score,
                                   "rebalance": rebalance, "initial_cash": initial_cash, "universe": universe,
                                   "engine": "python", "save": "false"}, timeout=600)
    if not isinstance(r, dict) or "error" in r:
        return r if isinstance(r, dict) else {"error": "后端返回格式不对"}
    keep = ("total_return_pct", "annualized_return_pct", "sharpe", "max_drawdown_pct", "excess_return_pct",
            "trade_count", "win_rate_pct", "benchmark", "score_history_start", "execution", "monte_carlo",
            "current_holdings")
    out = {k: r.get(k) for k in keep if k in r}
    if isinstance(out.get("monte_carlo"), dict):
        out["monte_carlo"].pop("band", None)
    out["warnings"] = (r.get("meta") or {}).get("warnings")
    return out


def portfolio(portfolio_id: int | None = None) -> object:
    if portfolio_id is None:
        rows = _get("/api/portfolio/portfolios")
        return [{k: p.get(k) for k in ("id", "name", "initial_cash", "cash", "default_strategy", "last_rebalance_date")}
                for p in rows] if isinstance(rows, list) else rows
    detail = _get(f"/api/portfolio/portfolios/{int(portfolio_id)}")
    try:
        detail = {**detail, "metrics": _get(f"/api/portfolio/portfolios/{int(portfolio_id)}/metrics")}
    except Exception as e:  # noqa: BLE001
        detail = {**detail, "metrics_error": str(e)[:120]}
    return detail


def portfolio_risk(portfolio_id: int, stress: bool = True) -> object:
    r = _get(f"/api/portfolio/portfolios/{int(portfolio_id)}/risk", {"stress": "true" if stress else "false"}, timeout=300)
    if isinstance(r, dict) and isinstance(r.get("component_var"), dict):  # 只留风险贡献前 10,控制回复长度
        r["component_var"]["positions"] = r["component_var"]["positions"][:10]
    return r


def data_freshness() -> object:
    h = _get("/api/system/beta-health")
    keep = ("latest_quote_date", "latest_score_date", "score_history_days", "factor_history_days", "universe_size",
            "data_quality", "backtest_ready", "ic_ready", "portfolio_ready")
    return {k: h.get(k) for k in keep} if isinstance(h, dict) else h


def _schema(props: dict, required: list | None = None) -> dict:
    return {"type": "object", "properties": props, "required": required or [], "additionalProperties": False}


TOOLS = {
    "stock_score": (stock_score, "某只 A 股最新的 V5 综合分和 10 个维度分、否决状态", _schema(
        {"code": {"type": "string", "description": "6 位代码,如 600519"}}, ["code"])),
    "top_scores": (top_scores, "V5 综合分前 N 名(可按申万一级行业过滤)", _schema(
        {"n": {"type": "integer", "minimum": 1, "maximum": 200, "default": 20},
         "industry": {"type": "string", "description": "申万一级行业名,可选"}})),
    "factor_ic": (factor_ic, "各评分维度的因子 IC / RankIC / IR(后端按数据日期缓存)", _schema(
        {"forward_days": {"type": "integer", "default": 20}, "period": {"type": "integer", "default": 60}})),
    "backtest_history": (backtest_history, "最近保存的回测记录(参数和主要指标)", _schema(
        {"limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 10}})),
    "run_backtest": (run_backtest, f"跑一次回测(不保存,天数上限 {MAX_BACKTEST_DAYS}),返回指标、成交与资金利用、蒙特卡洛",
                     _schema({"strategy": {"type": "string", "default": "composite"},
                              "days": {"type": "integer", "minimum": 20, "maximum": MAX_BACKTEST_DAYS, "default": 250},
                              "top_n": {"type": "integer", "minimum": 1, "maximum": 100, "default": 10},
                              "min_score": {"type": "number", "default": 50},
                              "rebalance": {"type": "string", "enum": ["daily", "weekly", "monthly"], "default": "weekly"},
                              "initial_cash": {"type": "number", "default": 100000},
                              "universe": {"type": "string", "enum": ["all", "csi300", "csi500", "csi800", "csi1000"],
                                           "default": "all"}})),
    "portfolio": (portfolio, "模拟盘组合:不给 id 列出全部;给 id 返回持仓、现金、盈亏和指标", _schema(
        {"portfolio_id": {"type": "integer"}})),
    "portfolio_risk": (portfolio_risk, "模拟盘组合事前风险:VaR / ES(五种算法)、各持仓和行业的风险贡献、历史情景压力测试、"
                       "相对沪深 300 跟踪误差", _schema({"portfolio_id": {"type": "integer"},
                                                    "stress": {"type": "boolean", "default": True}}, ["portfolio_id"])),
    "data_freshness": (data_freshness, "行情 / 评分最新日期、历史长度、数据质量概况", _schema({})),
}


# ── JSON-RPC ──
def handle(msg: dict) -> dict | None:
    mid, method, params = msg.get("id"), msg.get("method"), msg.get("params") or {}
    if mid is None:          # 通知(如 notifications/initialized),不回
        return None
    try:
        if method == "initialize":
            result = {"protocolVersion": params.get("protocolVersion") or DEFAULT_PROTOCOL,
                      "capabilities": {"tools": {"listChanged": False}}, "serverInfo": SERVER_INFO,
                      "instructions": "Stock Pilot 只读数据:评分、因子 IC、回测、模拟盘组合、数据新鲜度。不会写库或下单。"}
        elif method == "ping":
            result = {}
        elif method == "tools/list":
            result = {"tools": [{"name": k, "description": d, "inputSchema": s} for k, (_, d, s) in TOOLS.items()]}
        elif method == "tools/call":
            name = params.get("name")
            if name not in TOOLS:
                return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": f"没有工具 {name}"}}
            fn = TOOLS[name][0]
            try:
                data = fn(**(params.get("arguments") or {}))
                result = {"content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False, default=str)}],
                          "isError": isinstance(data, dict) and "error" in data}
            except Exception as e:  # noqa: BLE001  工具出错按 MCP 约定放进结果,不当协议错误
                result = {"content": [{"type": "text", "text": f"{type(e).__name__}: {str(e)[:300]}"}], "isError": True}
        else:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"不支持的方法 {method}"}}
        return {"jsonrpc": "2.0", "id": mid, "result": result}
    except Exception as e:  # noqa: BLE001
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32603, "message": str(e)[:300]}}


def serve(stdin=sys.stdin, stdout=sys.stdout) -> None:
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            stdout.write(json.dumps({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "解析失败"}}) + "\n")
            stdout.flush()
            continue
        batch = msg if isinstance(msg, list) else [msg]
        outs = [o for o in (handle(m) for m in batch if isinstance(m, dict)) if o is not None]
        for o in outs:
            stdout.write(json.dumps(o, ensure_ascii=False) + "\n")
        stdout.flush()


if __name__ == "__main__":
    serve()
