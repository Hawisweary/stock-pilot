#!/usr/bin/env python3
"""D5:看新旧引擎并行对比的结果,只读。

    ../venv-quant/bin/python scripts/paper_shadow_report.py [--db PATH] [--since 2026-12-28] [--replay]

--replay:用当时存下来的输入,让现在的引擎代码再算一遍,看和当时的结果是否一样(审计回放;改了引擎代码后也用它检查)。
"""
import argparse
import json
import os
import sqlite3
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

import config
from services.paper_shadow import run_engine


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=config.DB_PATH)
    ap.add_argument("--since", default="")
    ap.add_argument("--replay", action="store_true")
    a = ap.parse_args()
    conn = sqlite3.connect(f"file:{a.db}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='paper_shadow_runs'").fetchone():
        print("还没有对比记录")
        return 0
    rows = conn.execute("SELECT * FROM paper_shadow_runs WHERE run_at>=? ORDER BY id", (a.since,)).fetchall()
    by: dict = {}
    for r in rows:
        t = by.setdefault((str(r["trade_date"]), r["kind"]), [0, 0, 0])
        live = json.loads(r["live"])
        t[0] += 1
        t[1] += not r["same"]
        t[2] += len(live["fills"])
    for (day, kind), (n, bad, fills) in sorted(by.items()):
        print(f"{day} {'调仓' if kind == 'rebalance' else '单笔'} {n} 次、{fills} 笔成交,不一致 {bad} 次")
    for r in rows:
        if not r["same"]:
            print(f"  #{r['id']} 组合 {r['portfolio_id']} {r['trade_date']} {r['kind']}:", ";".join(json.loads(r["diffs"])))
    changed = 0
    if a.replay:
        for r in rows:
            old = json.loads(r["engine"]) if r["engine"] else None
            if old is not None and json.loads(json.dumps(run_engine(r["kind"], json.loads(r["inputs"])))) != old:
                changed += 1
                print(f"  #{r['id']} 重算结果和当时不同")
        print(f"重算 {len(rows)} 次,{changed} 次和当时不同")
    bad = sum(not r["same"] for r in rows)
    print(f"共 {len(rows)} 次对比,不一致 {bad} 次")
    return 1 if bad or changed else 0


if __name__ == "__main__":
    raise SystemExit(main())
