"""只读对比:交易信号用 SQLite 行情 vs ArcticDB 行情出,会多买 / 少卖哪些(D7 读取方迁移第 3 批第 ③ 组的准备)。

    python scripts/compare_signals.py                          # 默认最新完整交易日
    python scripts/compare_signals.py --date 2026-10-23 --top 10 --report x.json

影子库和 scripts/compare_scorers.py 同一套(A 原样抄 SQLite 行情,B 由 ArcticDB 生成前复权价;
stocks、新闻 / 资金流 / 综合分两边一样),信号代码一行不改。**真实库只读。**

比的信号:
- 选股(strategy_selector.select_top_n):动量、海龟、行业轮动、红利防守 —— 只看行情的几种
  (双均线 / 反转读的是因子值,属第 2 批;V5 类读综合分,和行情无关)
- 动量崩溃卖出(momentum_crash_reason):对全部在册股票算一遍,哪些会被判"崩溃"(模拟盘持仓遇到就卖)
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import tempfile
import time
from datetime import date, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import config  # noqa: E402
from scripts import compare_scorers as cs  # noqa: E402

STRATEGIES = ["momentum", "turtle", "sector_rotation", "dividend_defensive"]


def picks(path: str, strategy: str, top: int) -> dict:
    from services import strategy_selector as ss

    c = sqlite3.connect(path)
    c.row_factory = sqlite3.Row
    try:
        with cs._db(path, ss):
            rows, err = ss.select_top_n(c, strategy=strategy, top_n=top)
    finally:
        c.close()
    out = []
    for r in rows:
        d = r if isinstance(r, dict) else getattr(r, "__dict__", {})
        out.append((str(d.get("code")), d.get("score")))
    return {"codes": out, "error": err}


def crashes(path: str) -> dict[str, str]:
    from services.strategy_selector import momentum_crash_reason

    c = sqlite3.connect(path)
    try:
        out = {}
        for sid, code in c.execute("SELECT id, code FROM stocks WHERE is_active=1").fetchall():
            rows = c.execute("""SELECT trade_date, close, volume FROM stock_daily_quotes
                                WHERE stock_id=? AND close IS NOT NULL ORDER BY trade_date DESC LIMIT 25""",
                             (sid,)).fetchall()
            r = momentum_crash_reason(rows)
            if r:
                out[str(code)] = r
        return out
    finally:
        c.close()


def run(d: str, top: int = 10, days: int = 400, real: str | None = None, lib=None, strategies=None) -> dict:
    real = real or config.DB_PATH
    start = (date.fromisoformat(d) - timedelta(days=days)).isoformat()
    cs._WINDOW.clear()
    cs._WINDOW.update(lo=(date.fromisoformat(d) - timedelta(days=60)).isoformat(), hi=d)
    t0 = time.time()
    res = {"date": d, "top": top, "strategies": {}}
    with tempfile.TemporaryDirectory(prefix="cmp_signals_") as tmp:
        pa, pb = os.path.join(tmp, "sqlite.db"), os.path.join(tmp, "arctic.db")
        cs.build_sqlite_shadow(pa, real, start, d)
        cs.build_arctic_shadow(pb, real, start, d, lib=lib)
        from services import strategy_selector as ss

        orig = getattr(ss, "latest_trading_date", None)
        for name in (strategies or STRATEGIES):
            try:
                a, b = picks(pa, name, top), picks(pb, name, top)
                ca, cb = [x[0] for x in a["codes"]], [x[0] for x in b["codes"]]
                res["strategies"][name] = {
                    "sqlite": a["codes"], "arctic": b["codes"], "errors": [a["error"], b["error"]],
                    "same": len(set(ca) & set(cb)), "only_sqlite": sorted(set(ca) - set(cb)),
                    "only_arctic": sorted(set(cb) - set(ca)), "same_order": ca == cb}
            except Exception as e:  # noqa: BLE001
                res["strategies"][name] = {"exception": f"{type(e).__name__}: {e}"[:200]}
        if orig is not None:
            ss.latest_trading_date = orig
        ka, kb = crashes(pa), crashes(pb)
        res["momentum_crash"] = {"sqlite": len(ka), "arctic": len(kb), "both": len(set(ka) & set(kb)),
                                 "only_sqlite": sorted(set(ka) - set(kb))[:30],
                                 "only_arctic": sorted(set(kb) - set(ka))[:30]}
    res["secs"] = round(time.time() - t0, 1)
    return res


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--date", default=None)
    ap.add_argument("--top", type=int, default=10)
    ap.add_argument("--report", default=None)
    a = ap.parse_args(argv)
    d = a.date or config.latest_trading_date()
    r = run(d, a.top)
    print(f"[信号] {d} 前 {a.top} 只 · 用时 {r['secs']}s")
    for name, v in r["strategies"].items():
        if "exception" in v:
            print(f"[信号] {name} 报错 {v['exception']}")
            continue
        print(f"[信号] {name} 两边都选 {v['same']}/{a.top} · 顺序相同 {v['same_order']} · 只 SQLite 选 {v['only_sqlite']} · "
              f"只 ArcticDB 选 {v['only_arctic']}" + (f" · 提示 {v['errors']}" if any(v["errors"]) else ""))
    m = r["momentum_crash"]
    print(f"[信号] 动量崩溃 SQLite {m['sqlite']} 只 · ArcticDB {m['arctic']} 只 · 两边都判 {m['both']} · "
          f"只 SQLite 判 {m['only_sqlite'][:10]} · 只 ArcticDB 判 {m['only_arctic'][:10]}")
    if a.report:
        with open(a.report, "w", encoding="utf-8") as fh:
            json.dump(r, fh, ensure_ascii=False, indent=2, default=str)
    return 0


if __name__ == "__main__":
    sys.exit(main())
