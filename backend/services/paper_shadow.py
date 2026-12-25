"""新旧引擎并行对比(D5):旧流程(portfolio_svc)照常成交;它用到的现金、持仓、价格、名单在这里记下来,
旧流程做完后让新引擎(paper_engine)用同一份输入再算一遍,只比较、不下单。

- 旧流程的结果永远不受影响:这里每个函数出错都只写日志
- 每次对比存一行 paper_shadow_runs:一致与否、差异、完整输入(也是这次调仓的决策快照,可以重算)
- 关掉:环境变量 AFR_PAPER_SHADOW=0
"""
from __future__ import annotations

import functools
import json
import logging
import os
import threading
from contextvars import ContextVar
from datetime import datetime
from typing import Optional

from services.paper_engine import Account, Lot, Prices, Rejected, order, rebalance, rules

logger = logging.getLogger(__name__)
_active: ContextVar[Optional["Recorder"]] = ContextVar("paper_shadow", default=None)
_buffer: list[dict] = []                 # 还没写库的结果(外层事务没提交时先攒着)
_MAX_BUFFER = 200
_lock = threading.Lock()


class Recorder:
    def __init__(self, kind: str):
        self.kind, self.step = kind, None
        self.inp: dict = {}              # 输入
        self.live: dict = {"fills": [], "rejected": None}
        self.codes: dict[int, str] = {}  # stock_id → 代码
        self.done = False


def enabled() -> bool:
    return os.getenv("AFR_PAPER_SHADOW", "1") != "0"


def _safe(fn):
    """旧流程里调用的记录函数:没在记录就什么都不做,出错只写日志并放弃这次对比。"""
    @functools.wraps(fn)
    def w(*a, **k):
        rec = _active.get()
        if rec is None:
            return None
        try:
            return fn(rec, *a, **k)
        except Exception as e:  # noqa: BLE001
            logger.warning("[并行对比] 记录失败,放弃这次对比: %s", e)
            rec.inp["broken"] = str(e)[:200]
    return w


# ── 旧流程里的记录点 ──
@_safe
def begin(rec, conn, pf, day: str, settings: dict, **params) -> None:
    """旧流程动手之前:现金和持仓。"""
    if rec.inp:                          # 调仓里面的单笔成交:外层已经记过
        return
    pid = int(pf["id"])
    rows = conn.execute(
        """SELECT s.code, l.shares, l.avg_cost, l.buy_date, l.stock_id FROM portfolio_lots l JOIN stocks s ON s.id=l.stock_id
           WHERE l.portfolio_id=? AND l.shares>0 ORDER BY l.stock_id, l.buy_date, l.id""", (pid,)).fetchall()
    rec.codes = {int(r[4]): r[0] for r in rows}
    rec.inp = {"portfolio_id": pid, "market": dict(pf).get("market") or "cn_a", "day": day, "cash": float(pf["cash"]),
               "lots": [[r[0], int(r[1]), float(r[2]), r[3]] for r in rows], "max_weight_pct": settings["max_weight_pct"],
               "min_cash_pct": settings["min_cash_pct"], "trade": {}, "band": {}, "size": {}, "mark": {}, "others": {}, "keep": [], **params}


@_safe
def step(rec, name: Optional[str], stock_id: Optional[int] = None) -> None:
    """接下来算总资产是用在哪一步。"""
    rec.step = f"{name}:{rec.codes.get(int(stock_id))}" if stock_id is not None else name


@_safe
def marks(rec, prices: dict) -> None:
    if rec.step and rec.inp:
        rec.inp["mark"][rec.step] = {c: float(p or 0) for c, p in prices.items()}


@_safe
def others(rec, stock_id: int, rows) -> None:
    rec.inp["others"][rec.codes[int(stock_id)]] = {rec.codes[int(sid)]: float(p or 0) for sid, p in rows}


@_safe
def size(rec, code: str, price) -> None:
    rec.inp["size"][code] = float(price) if price else None


@_safe
def keep(rec, code: str) -> None:
    rec.inp["keep"].append(code)


@_safe
def quote(rec, code: str, stock_id: int, tq) -> None:
    rec.codes[int(stock_id)] = code
    rec.inp["trade"][code] = float(tq.raw_price or 0)
    if tq.limit_up or tq.limit_down:
        rec.inp["band"][code] = [tq.limit_up, tq.limit_down]


@_safe
def end(rec, conn) -> None:
    """旧流程做完、提交之前:它自己的成交、现金、持仓。"""
    pid = rec.inp["portfolio_id"]
    rec.live["cash"] = float(conn.execute("SELECT cash FROM portfolios WHERE id=?", (pid,)).fetchone()[0])
    rec.live["positions"] = {r[0]: [int(r[1]), float(r[2])] for r in conn.execute(
        """SELECT s.code, p.shares, p.avg_cost FROM portfolio_positions p JOIN stocks s ON s.id=p.stock_id
           WHERE p.portfolio_id=? AND p.shares>0""", (pid,))}
    rec.done = True


def _fill(rec: Recorder, res: dict) -> None:
    rec.live["fills"].append([res["action"].upper(), res["code"], int(res["shares"]), float(res["price"]), float(res["cash_delta"])])


# ── 装饰器 ──
def watch(kind: str):
    """kind="rebalance" 包整次调仓;kind="trade" 包单笔成交(在调仓里面时只登记成交)。"""
    def deco(fn):
        @functools.wraps(fn)
        def w(*a, **k):
            outer = _active.get()
            if outer is not None:
                res = fn(*a, **k)
                try:
                    if kind == "trade" and "error" not in res:
                        _fill(outer, res)
                except Exception as e:  # noqa: BLE001
                    outer.inp["broken"] = str(e)[:200]
                return res
            if not enabled():
                return fn(*a, **k)
            rec = Recorder(kind)
            token = _active.set(rec)
            try:
                res = fn(*a, **k)
            finally:
                _active.reset(token)
            try:
                if kind == "trade":
                    if "error" in res:
                        rec.live["rejected"] = res["error"]
                        rec.done = bool(rec.inp.get("trade"))       # 还没取价就被拒的(代码写错之类)不比
                    else:
                        _fill(rec, res)
                if rec.done:
                    row = _pack(compare(rec.kind, rec.inp, rec.live))
                    with _lock:
                        _buffer.append(row)
                        del _buffer[:-_MAX_BUFFER]
                if k.get("_conn") is None:                          # 外层还开着事务时先不写库,由外层收尾时写
                    flush()
            except Exception as e:  # noqa: BLE001
                logger.warning("[并行对比] 失败: %s", e)
            return res
        return w
    return deco


# ── 新引擎重算 ──
class _Asked(dict):
    """记下新引擎问过、但旧流程从没取过价的代码:说明两边想做的事不一样。"""
    def __init__(self, *a):
        super().__init__(*a)
        self.missing: list[str] = []

    def get(self, code, default=None):
        if code not in self:
            self.missing.append(code)
        return super().get(code, default)


def run_engine(kind: str, inp: dict) -> dict:
    """用存下来的输入重算;同一份输入永远得到同一个结果(审计回放也用它)。"""
    acct = Account(rules(inp["market"]), inp["cash"], [Lot(*x) for x in inp["lots"]])
    trade = _Asked(inp["trade"])
    px = Prices(trade, lambda s: inp["mark"].get(s, {}), size=inp["size"], band={c: tuple(b) for c, b in inp["band"].items()},
                others=lambda c: inp["others"].get(c))
    kw = {"max_weight_pct": inp["max_weight_pct"], "min_cash_pct": inp["min_cash_pct"]}
    out: dict = {"rejected": None, "skipped": []}
    if kind == "rebalance":
        fills, out["skipped"] = rebalance(acct, [(c, s) for c, s in inp["targets"]], inp["day"], px, style=inp["style"],
                                          trim_to_target=inp["trim_to_target"], keep=inp["keep"], **kw)
    else:
        try:
            fills = [order(acct, inp["action"], inp["code"], inp["shares"], inp["day"], px, skip_risk=inp["skip_risk"], **kw)]
        except Rejected as e:
            fills, out["rejected"] = [], str(e)
    out.update(fills=[[f.action, f.code, f.shares, f.price, round(f.cash_delta, 2)] for f in fills], cash=acct.cash,
               positions={c: [p["shares"], p["avg_cost"]] for c, p in acct.positions().items()}, missing=trade.missing)
    return out


def _differences(live: dict, new: dict) -> list[str]:
    d = []
    if live["rejected"] or new["rejected"]:
        if bool(live["rejected"]) != bool(new["rejected"]):
            d.append(f"旧:{live['rejected'] or '成交'};新:{new['rejected'] or '成交'}")
        return d
    for act in ("SELL", "BUY"):
        a, b = ({f[1]: f for f in x["fills"] if f[0] == act} for x in (live, new))
        for c in sorted(set(a) | set(b)):
            x, y = a.get(c), b.get(c)
            name = "买" if act == "BUY" else "卖"
            if not x or not y:
                d.append(f"{name} {c}:旧 {x[2] if x else 0} 股,新 {y[2] if y else 0} 股")
            elif x[2] != y[2] or abs(x[3] - y[3]) > 1e-4 or abs(x[4] - y[4]) > 0.02:
                d.append(f"{name} {c}:旧 {x[2:]},新 {y[2:]}")
    if abs(live["cash"] - new["cash"]) > 0.05:
        d.append(f"现金:旧 {live['cash']:.2f},新 {new['cash']:.2f}")
    for c in sorted(set(live["positions"]) | set(new["positions"])):
        x, y = live["positions"].get(c, [0, 0]), new["positions"].get(c, [0, 0])
        if x[0] != y[0] or abs(x[1] - y[1]) > 0.002:
            d.append(f"持仓 {c}:旧 {x},新 {y}")
    if new["missing"]:
        d.append(f"新引擎想交易、旧流程没碰的:{','.join(sorted(set(new['missing'])))}")
    return d


def compare(kind: str, inp: dict, live: dict) -> dict:
    row = {"run_at": datetime.now().isoformat(timespec="seconds"), "portfolio_id": inp.get("portfolio_id"), "trade_date": inp.get("day"),
           "kind": kind, "inputs": inp, "live": live, "engine": None}
    try:
        if inp.get("broken"):
            raise RuntimeError(f"输入没记全:{inp['broken']}")
        row["engine"] = run_engine(kind, inp)
        row["diffs"] = _differences(live, row["engine"])
    except Exception as e:  # noqa: BLE001 — 新引擎算不出来也算一条差异
        row["diffs"] = [f"新引擎出错:{type(e).__name__} {str(e)[:150]}"]
    return row


# ── 存 / 查 ──
_COLS = ("run_at", "portfolio_id", "trade_date", "kind", "same", "diffs", "inputs", "live", "engine")


def _pack(r: dict) -> dict:
    """转成能直接写库的一行(在这里转,坏数据只丢这一条,不卡住后面的)。"""
    js = lambda x: json.dumps(x, ensure_ascii=False)  # noqa: E731
    return {**r, "same": int(not r["diffs"]), **{k: js(r[k]) for k in ("diffs", "inputs", "live", "engine")}}


_DDL = """CREATE TABLE IF NOT EXISTS paper_shadow_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT, run_at TEXT NOT NULL, portfolio_id INTEGER NOT NULL, trade_date TEXT, kind TEXT NOT NULL,
    same INTEGER NOT NULL, diffs TEXT NOT NULL, inputs TEXT NOT NULL, live TEXT NOT NULL, engine TEXT)"""


def flush() -> int:
    """把攒着的结果写库。库忙时最多等 2 秒,写不进去留到下次,不拖住调仓。"""
    from db_util import connect_db

    with _lock:
        rows, _buffer[:] = list(_buffer), []
    if not rows:
        return 0
    try:
        conn = connect_db(write=True)
        try:
            conn.execute("PRAGMA busy_timeout=2000")
            conn.execute(_DDL)
            conn.executemany(f"INSERT INTO paper_shadow_runs ({', '.join(_COLS)}) VALUES ({', '.join('?' * len(_COLS))})",
                             [[r[c] for c in _COLS] for r in rows])
            conn.commit()
        finally:
            conn.close()
    except Exception as e:  # noqa: BLE001
        logger.warning("[并行对比] 写库失败,留到下次: %s", e)
        with _lock:
            _buffer[:0] = rows
        return 0
    for r in rows:
        if not r["same"]:
            logger.warning("[并行对比] 组合 %s %s %s 不一致: %s", r["portfolio_id"], r["trade_date"], r["kind"], r["diffs"][:300])
    return len(rows)


def recent(conn, since: str) -> dict:
    """since 之后的对比次数和不一致的次数;还没有这张表时都是 0。"""
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='paper_shadow_runs'").fetchone():
        return {"runs": 0, "different": 0}
    n, same = conn.execute("SELECT COUNT(*), COALESCE(SUM(same),0) FROM paper_shadow_runs WHERE run_at>=?", (since,)).fetchone()
    return {"runs": n, "different": n - same}
