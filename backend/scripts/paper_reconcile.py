#!/usr/bin/env python3
"""D5:把每个模拟组合的全部成交流水用新引擎重放一遍,和库里的现金、持仓、成本比。只读。

    ../venv-quant/bin/python scripts/paper_reconcile.py [--db PATH] [--detail]
"""
import argparse
import collections
import os
import sqlite3
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

import config
from services.paper_engine import replay


def check(conn: sqlite3.Connection, pid: int) -> dict:
    p = conn.execute("SELECT * FROM portfolios WHERE id=?", (pid,)).fetchone()
    rows = [dict(r) for r in conn.execute("SELECT * FROM trade_journal WHERE portfolio_id=? ORDER BY id", (pid,))]
    acct, issues = replay(rows, p["market"] if "market" in p.keys() else "cn_a", p["initial_cash"])
    db = {r[0]: (int(r[1]), float(r[2])) for r in conn.execute(
        "SELECT s.code, x.shares, x.avg_cost FROM portfolio_positions x JOIN stocks s ON s.id=x.stock_id WHERE x.portfolio_id=? AND x.shares>0", (pid,))}
    mine = {c: (v["shares"], v["avg_cost"]) for c, v in acct.positions().items()}
    return {"id": pid, "name": p["name"], "trades": len(rows), "cash_diff": round(acct.cash - p["cash"], 2),
            "shares_diff": {c: (mine.get(c, (0, 0))[0], db.get(c, (0, 0))[0]) for c in set(mine) | set(db) if mine.get(c, (0, 0))[0] != db.get(c, (0, 0))[0]},
            "cost_diff": {c: (mine[c][1], db[c][1]) for c in set(mine) & set(db) if abs(mine[c][1] - db[c][1]) > 0.0015}, "issues": issues}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=config.DB_PATH)
    ap.add_argument("--detail", action="store_true")
    a = ap.parse_args()
    conn = sqlite3.connect(f"file:{a.db}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    bad = 0
    for (pid,) in conn.execute("SELECT id FROM portfolios ORDER BY id").fetchall():
        r = check(conn, pid)
        ok = abs(r["cash_diff"]) < 0.05 and not r["shares_diff"] and not r["cost_diff"]
        bad += not ok
        print(f"{r['id']:>3} {r['name']} {r['trades']} 笔 {'对上' if ok else '对不上'} | 现金差 {r['cash_diff']} | 股数差 {r['shares_diff'] or '无'} | 成本差 {r['cost_diff'] or '无'}"
              f" | {dict(collections.Counter(i['kind'] for i in r['issues'])) or '没有违反规则'}")
        if a.detail:
            for i in r["issues"][:20]:
                print("     ", i)
    print("全部对上" if not bad else f"{bad} 个对不上")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
