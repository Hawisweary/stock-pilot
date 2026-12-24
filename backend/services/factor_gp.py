"""因子挖掘(模板随机搜索 + 样本外检验,P16 改法 4,2026-12-09 重写)。

以前的问题(12/9 查明):
- 每个候选只算最新一天的值就去算 IC,历史上没有值 → IC 样本为空,"适应度"恒为 −999 或无意义;
  表达式引擎的 Ref / Delta 还取的是未来值(Delta 在最新一天恒为 0,已在 factor_expression 修)
- 按全部历史挑选、在同一份数据上下结论;只记前 3 名,事后算不清试了多少次;每个候选都注册成因子、堆进登记表

现在:
- 行情面板一次读进内存(AFR_RESEARCH_ENGINE=arctic 时读 ArcticDB 前复权,否则 SQLite adj_close),
  每个公式在面板上整段算出历史值(和 factor_expression 同一套语法)
- 按时间切段:前段挑选、后段(默认后 30%)检验,中间空 forward_days + IC_ENTRY_LAG 个交易日
- 适应度 = 挑选段逐日 Rank IC 的 Newey-West t(看稳定性,不只看均值),方向按挑选段 IC 符号定
- 前 top_k 名的 IC / NW t / 有效样本只在检验段上报告;另报本轮试验数 N、N 个无效公式里最好那个的期望 t、
  扣掉后的 t,DSR 只作参考
- 全部候选(含落选)写进 factor_gp_run_details.report_json(P12 试验账本的先行版);落选候选不写因子值,
  只有前 top_k 名注册成表达式因子(写最新一天的值,方向为负时注册成 −(公式))
"""
from __future__ import annotations

import json
import random
import sqlite3
from datetime import date, timedelta
from typing import Dict, List, Optional

import numpy as np
import pandas as pd

from config import DB_PATH

# 每条都是比值,股票之间能比大小(12/24 改:以前有 4 条算出来是价格或价差,等于在给股价高低排名)
_TEMPLATES = [
    "Delta($adj_close, {n}) / Ref($adj_close, {n})",
    "$adj_close / Mean($adj_close, {k}) - 1",
    "Std($adj_close, {k}) / Mean($adj_close, {k})",
    "Delta($volume, {n}) / Mean($volume, {k})",
    "Mean($adj_close, {k}) / Mean($adj_close, {m}) - 1",
    "($high - $low) / $close",
]

_GP_NS = [1, 3, 5, 10, 20]
HISTORY_DAYS = 750  # 默认读最近 750 个交易日:后 30% 检验段约 225 天,20 日期限有效样本 ≈ 11


def _random_formula(rng: random.Random) -> str:
    tpl = rng.choice(_TEMPLATES)
    n = rng.choice(_GP_NS)
    k = rng.choice(_GP_NS[1:])                             # 1 天的均值就是当天、1 天的波动恒为 0,不抽
    m = rng.choice([x for x in _GP_NS[1:] if x != k])
    return tpl.format(n=n, k=k, m=m)


# ---------- 面板 ----------

def load_panel(history_days: int = HISTORY_DAYS, end: Optional[str] = None,
               engine: Optional[str] = None) -> Dict[str, pd.DataFrame]:
    """{adj_close, high, low, volume, close}: 日期 × 代码。engine="sqlite" 强制读 SQLite(核对旧数据用)。"""
    from services.research_quotes import use_arctic

    end_d = date.fromisoformat(end) if end else date.today()
    start = (end_d - timedelta(days=int(history_days * 1.6) + 60)).isoformat()
    if engine != "sqlite" and use_arctic():
        from services.research_quotes import arctic_quotes

        df = arctic_quotes(start, end_d.isoformat(), columns=("close", "high", "low", "volume"))
        df = df.rename(columns={"close": "adj_close"})
    else:
        from db_util import connect_db

        conn = connect_db(ro=True)
        try:
            df = pd.read_sql_query(
                """SELECT s.code, q.trade_date, COALESCE(q.adj_close, q.close) AS adj_close,
                          q.high, q.low, q.volume
                   FROM stock_daily_quotes q JOIN stocks s ON s.id = q.stock_id
                   WHERE s.is_active=1 AND q.trade_date BETWEEN ? AND ?
                     AND COALESCE(q.adj_close, q.close) IS NOT NULL""",
                conn, params=(start, end_d.isoformat()),
            )
        finally:
            conn.close()
    if df.empty:
        return {}
    out = {c: df.pivot_table(index="trade_date", columns="code", values=c, aggfunc="last").sort_index()
           for c in ("adj_close", "high", "low", "volume")}
    keep = out["adj_close"].index[-history_days:]
    out = {k: v.reindex(keep) for k, v in out.items()}
    out["close"] = out["adj_close"]
    return out


def eval_panel(formula: str, panel: Dict[str, pd.DataFrame]):
    """factor_expression 时序语法在面板上整段求值(Ref / Delta 取过去值;Rank = 当天截面百分位)。"""
    from services.factor_expression import FIELD_MAP, ExpressionError, _parse_ts_formula

    def num(node, default):
        if node is None:
            return default
        if node.kind != "number":
            raise ExpressionError("窗口参数必须是数字")
        return int(node.value)

    def ev(node):
        if node.kind == "number":
            return float(node.value)
        if node.kind == "field":
            return panel[FIELD_MAP[str(node.value)]]
        if node.kind == "unop":
            x = ev(node.children[0])
            return -x if node.value == "-" else x
        if node.kind == "binop":
            a, b = ev(node.children[0]), ev(node.children[1])
            op = node.value
            if op == "+":
                return a + b
            if op == "-":
                return a - b
            if op == "*":
                return a * b
            if isinstance(b, float):
                return a / b if abs(b) > 1e-12 else a * 0.0
            r = a / b.where(b.abs() > 1e-12)
            return r.mask(b.abs() <= 1e-12, 0.0)
        if node.kind == "call":
            fn = str(node.value)
            x = ev(node.children[0])
            arg = node.children[1] if len(node.children) > 1 else None
            if fn == "Ref":
                return x.shift(num(arg, 1))
            if fn == "Mean":
                n = max(1, num(arg, 5))
                return x.rolling(n, min_periods=n).mean()
            if fn == "Std":
                n = max(2, num(arg, 5))
                return x.rolling(n, min_periods=n).std(ddof=0)
            if fn == "Delta":
                return x - x.shift(num(arg, 1))
            if fn == "Abs":
                return x.abs()
            if fn == "Log":
                return np.log(x.abs() + 1e-9)
            if fn == "Rank":
                return x.rank(axis=1, pct=True)
        raise ExpressionError(f"未知节点 {node.kind}")

    out = ev(_parse_ts_formula(formula))
    if isinstance(out, float):
        raise ExpressionError("公式结果是常数")
    return out.where(panel["adj_close"].notna())


# ---------- 搜索 ----------

def run_gp_search(
    *,
    population: int = 12,
    generations: int = 8,
    forward_days: int = 20,
    top_k: int = 3,
    test_frac: float = 0.3,
    history_days: int = HISTORY_DAYS,
    seed: Optional[int] = None,
    register: bool = True,
    log: bool = True,
    panel: Optional[Dict[str, pd.DataFrame]] = None,
    backfill_history: bool = True,
) -> dict:
    """随机抽 population × generations 个模板公式(去重),挑选段按 NW t 排名,前 top_k 名在检验段上报告。"""
    from scipy.stats import norm

    from services.d2_eval import forward_returns
    from services.factor_oos import daily_rank_ic, deflate, entry_lag, ic_stats, split_dates

    rng = random.Random(seed)
    formulas: List[str] = []
    for _ in range(population * generations):
        f = _random_formula(rng)
        if f not in formulas:
            formulas.append(f)

    panel = panel if panel is not None else load_panel(history_days)
    if not panel:
        return {"error": "没有行情面板"}
    lag = entry_lag()
    fwd = forward_returns(panel["adj_close"], forward_days, lag)
    dates = [d for d, n in fwd.notna().sum(axis=1).items() if n >= 30]
    sel, test = split_dates(dates, forward_days, test_frac, lag)
    if len(sel) < 20 or not test:
        return {"error": f"日期不够切段:挑选段 {len(sel)}、检验段 {len(test)}(共 {len(dates)} 个有前瞻收益的日子)"}

    # 不留每个候选的整块信号(750 天 × 5000 只 ≈ 30MB 一个,几十个就上 GB);只留挑选段 IC,前几名再算一次
    trials, sel_ic = [], {}
    sigs: Dict[str, pd.DataFrame] = {}
    for f in formulas:
        rec = {"formula": f}
        try:
            sig = eval_panel(f, panel)
            ic = daily_rank_ic(sig.reindex(sel), fwd.reindex(sel))
            if len(ic) < 10:
                rec["error"] = "挑选段有效日子不足"
            else:
                st = ic_stats(ic, forward_days)
                rec.update({"sel_mean_ic": st["mean_ic"], "sel_nw_t": st["nw_t"], "sel_n_eff": st["n_eff"],
                            "direction": 1 if (st["mean_ic"] or 0) >= 0 else -1})
                sel_ic[f] = ic
        except Exception as e:  # noqa: BLE001 —— 单个公式出错只记下,不影响其它
            rec["error"] = str(e)[:120]
        trials.append(rec)

    scored = [t for t in trials if t.get("sel_nw_t") is not None]
    scored.sort(key=lambda t: -abs(t["sel_nw_t"]))
    bonf_t = float(norm.ppf(1 - 0.05 / (2 * max(1, top_k))))
    sel_ts = [t["sel_nw_t"] for t in scored]
    picked: List[dict] = []
    for t in scored:  # 去掉和已选的几乎一样的(如 Rank(x) 和 x 的 Rank IC 完全相同)
        if len(picked) >= top_k:
            break
        dup = next((p["formula"] for p in picked
                    if abs(sel_ic[t["formula"]].corr(sel_ic[p["formula"]])) > 0.98), None)
        if dup:
            t["same_as"] = dup
            continue
        picked.append(t)
    winners = []
    for rank, t in enumerate(picked, 1):
        sigs[t["formula"]] = eval_panel(t["formula"], panel)
        sig = sigs[t["formula"]] * t["direction"]
        st = ic_stats(daily_rank_ic(sig.reindex(test), fwd.reindex(test)), forward_days)
        d = deflate(t["sel_nw_t"], sel_ts)
        w = {
            **t,
            "rank": rank,
            "formula_used": t["formula"] if t["direction"] > 0 else f"-({t['formula']})",
            "sel_t_minus_expected_max": d["t_minus_expected_max"],
            "test_mean_ic": st["mean_ic"], "test_nw_t": st["nw_t"], "test_n_eff": st["n_eff"],
            "test_significant": bool(st["significant"]),
            "test_significant_bonferroni": bool(st["nw_t"] is not None and st["sample_ok"]
                                                and abs(st["nw_t"]) >= bonf_t),
        }
        t["winner"] = rank
        winners.append(w)

    report = {
        "forward_days": forward_days,
        "entry_lag": lag,
        "select": {"start": sel[0], "end": sel[-1], "days": len(sel)},
        "test": {"start": test[0], "end": test[-1], "days": len(test)},
        "gap_days": forward_days + lag,
        "fitness": "挑选段逐日 Rank IC 的 NW t(滞后 forward_days−1),方向按挑选段 IC 符号",
        "selection_bias": deflate(sel_ts[0], sel_ts) if sel_ts else None,
        "bonferroni_t": round(bonf_t, 2),
        "trials": trials,
    }

    if register:
        from services.factor_expression import compute_expression

        for w in winners:
            out = compute_expression(w["formula_used"], f"gp_{w['rank']}_{date.today():%m%d}")
            w["factor_id"] = out.get("factor_id")
            w["register_error"] = out.get("error")
            if backfill_history and w["factor_id"] and w["test_significant"]:
                # 检验段显著的才补历史,而且只补检验段起(挑选时没看过的日子):拿它回测才是样本外
                try:
                    w["history"] = write_signal_history(w["factor_id"], sigs[w["formula"]] * w["direction"],
                                                        test[0])
                except Exception as e:  # noqa: BLE001
                    w["history"] = {"error": str(e)[:120]}

    run_id = _log_gp_run(winners, population, generations, report) if log else None
    return {
        "run_id": run_id,
        "evaluated": len(scored),
        "n_trials": len(trials),
        "winners": winners,
        "forward_days": forward_days,
        "report": {k: v for k, v in report.items() if k != "trials"},
        "note": "挑选只用挑选段;前几名的 IC / NW t 只看检验段;研究用,未经准入",
    }


def write_signal_history(factor_id: str, signal: pd.DataFrame, start: str,
                         commit_every: int = 20000) -> dict:
    """把面板求出的因子值(日期 × 代码)从 start 起写进 factor_values(分批提交,不长时间占写锁)。"""
    from services.factor_factory import _upsert_factor, init_factor_store

    sig = signal.loc[signal.index >= start]
    conn = init_factor_store()
    try:
        sid_of = {code: sid for sid, code in conn.execute("SELECT id, code FROM stocks")}
        n = 0
        for dt, row in sig.iterrows():
            for code, v in row.dropna().items():
                sid = sid_of.get(code)
                if sid is None or not np.isfinite(v):
                    continue
                _upsert_factor(conn, sid, str(dt), factor_id, float(v))
                n += 1
                if n % commit_every == 0:
                    conn.commit()
        conn.commit()
    finally:
        conn.close()
    return {"rows": n, "start": str(sig.index.min()) if len(sig) else None,
            "end": str(sig.index.max()) if len(sig) else None, "dates": int(len(sig))}


def _log_gp_run(winners: List[dict], population: int, generations: int, report: dict) -> int:
    conn = sqlite3.connect(DB_PATH)
    try:
        ensure_gp_tables(conn)
        cur = conn.execute(
            """INSERT INTO factor_gp_runs (status, population, generations, candidates_json)
               VALUES ('done', ?, ?, ?)""",
            (population, generations, json.dumps(winners, ensure_ascii=False)),
        )
        rid = int(cur.lastrowid)
        conn.execute("INSERT INTO factor_gp_run_details (run_id, report_json) VALUES (?, ?)",
                     (rid, json.dumps(report, ensure_ascii=False)))
        conn.commit()
        return rid
    finally:
        conn.close()


def ensure_gp_tables(conn: Optional[sqlite3.Connection] = None) -> None:
    own = conn is None
    if own:
        conn = sqlite3.connect(DB_PATH)
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS factor_gp_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            job_id TEXT,
            status TEXT DEFAULT 'pending',
            population INTEGER,
            generations INTEGER,
            candidates_json TEXT,
            created_at TEXT DEFAULT (datetime('now'))
        );
        CREATE TABLE IF NOT EXISTS factor_gp_run_details (
            run_id INTEGER PRIMARY KEY,
            report_json TEXT,
            created_at TEXT DEFAULT (datetime('now'))
        );
    """)
    conn.commit()
    if own:
        conn.close()


def list_gp_runs(limit: int = 20) -> List[dict]:
    ensure_gp_tables()
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        """SELECT r.*, d.report_json FROM factor_gp_runs r
           LEFT JOIN factor_gp_run_details d ON d.run_id = r.id
           ORDER BY r.id DESC LIMIT ?""", (limit,)
    ).fetchall()
    conn.close()
    out = []
    for r in rows:
        d = dict(r)
        if d.get("candidates_json"):
            try:
                d["candidates"] = json.loads(d["candidates_json"])
            except json.JSONDecodeError:
                d["candidates"] = []
        rep = d.pop("report_json", None)
        if rep:
            try:
                rj = json.loads(rep)
                d["report"] = {k: v for k, v in rj.items() if k != "trials"}
                d["n_trials"] = len(rj.get("trials") or [])
            except json.JSONDecodeError:
                pass
        out.append(d)
    return out
