#!/usr/bin/env python3
"""推荐监控:按当前回测引擎重评已评估过的推荐结果(strategy_recommendation_outcomes)。

背景:2026-12-08 回测引擎修了"次日开盘成交却用当天收盘出信号"(偷看当天)。每日任务只给还没评估的
推荐算结果,已评估的旧行仍是旧引擎口径,命中率会新旧混在一起。这个脚本把已评估的行按新引擎重算一遍。

做法:
1. 只读:对表里出现过的策略各跑一次回测(和每日任务同样的参数:回看 500 天、每周调仓),
   按新引擎算每条推荐的前瞻收益;基准收益沿用表里已存的值(和引擎无关),不联网。
2. 打印新旧对比(按 策略 × 周期:条数、命中率、平均超额)。
3. 不加 --dry-run 才写:先把整张表备份成 strategy_recommendation_outcomes_bak_<日期>
   (已存在就停下,不覆盖),然后一个短事务更新。新引擎算不出的行(交易日不够等)
   清回未评估,交给每日任务以后再算。有策略回测失败时不写库,直接停下(避免把它的行都清空)。

用法:
  ../venv-quant/bin/python scripts/reevaluate_recommendation_outcomes.py --dry-run
  ../venv-quant/bin/python scripts/reevaluate_recommendation_outcomes.py
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import config
from services.strategy_recommendation_monitor import _load_strategy_return_cache, strategy_forward_return

TABLE = "strategy_recommendation_outcomes"


def _load_rows(conn: sqlite3.Connection) -> list[dict]:
    cur = conn.execute(
        f"""SELECT trade_date, horizon_days, primary_strategy, strategy_return_pct,
                   benchmark_return_pct, excess_return_pct, hit
            FROM {TABLE} WHERE evaluated_at IS NOT NULL ORDER BY trade_date, horizon_days"""
    )
    cols = [c[0] for c in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def reevaluate(rows: list[dict], cache: dict[str, dict[str, float]], today: str) -> list[dict]:
    """给每行算新值:new_strategy_return_pct / new_excess_return_pct / new_hit(算不出时都是 None)。"""
    out = []
    for r in rows:
        new = dict(r)
        sr = strategy_forward_return(cache.get(r["primary_strategy"]) or {}, r["trade_date"], int(r["horizon_days"]), today)
        bench = r["benchmark_return_pct"]
        if sr is None or bench is None:
            new.update(new_strategy_return_pct=None, new_excess_return_pct=None, new_hit=None)
        else:
            s_pct = round(sr * 100, 3)
            ex = round(s_pct - float(bench), 3)
            new.update(new_strategy_return_pct=s_pct, new_excess_return_pct=ex, new_hit=1 if ex > 0 else 0)
        out.append(new)
    return out


def summarize(results: list[dict]) -> dict:
    groups: dict[str, list[dict]] = defaultdict(list)
    for r in results:
        groups[f"{r['primary_strategy']}|{r['horizon_days']}"].append(r)
        groups[f"全部|{r['horizon_days']}"].append(r)

    def _rate(vals):
        vals = [v for v in vals if v is not None]
        return round(sum(vals) / len(vals), 3) if vals else None

    def _avg(vals):
        vals = [float(v) for v in vals if v is not None]
        return round(sum(vals) / len(vals), 2) if vals else None

    return {
        k: {
            "条数": len(g),
            "命中率_旧": _rate(r["hit"] for r in g),
            "命中率_新": _rate(r["new_hit"] for r in g),
            "平均超额%_旧": _avg(r["excess_return_pct"] for r in g),
            "平均超额%_新": _avg(r["new_excess_return_pct"] for r in g),
            "新引擎算不出": sum(1 for r in g if r["new_hit"] is None),
        }
        for k, g in sorted(groups.items())
    }


def write(conn: sqlite3.Connection, results: list[dict], backup_table: str) -> dict:
    exists = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (backup_table,)
    ).fetchone()
    if exists:
        raise SystemExit(f"备份表 {backup_table} 已存在,不覆盖,停下")
    updated = reset = 0
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute(f"CREATE TABLE {backup_table} AS SELECT * FROM {TABLE}")
        for r in results:
            if r["new_hit"] is None:
                conn.execute(
                    f"""UPDATE {TABLE} SET strategy_return_pct=NULL, excess_return_pct=NULL, hit=NULL,
                           evaluated_at=NULL, updated_at=datetime('now')
                        WHERE trade_date=? AND horizon_days=?""",
                    (r["trade_date"], r["horizon_days"]),
                )
                reset += 1
            else:
                conn.execute(
                    f"""UPDATE {TABLE} SET strategy_return_pct=?, excess_return_pct=?, hit=?,
                           evaluated_at=datetime('now'), updated_at=datetime('now')
                        WHERE trade_date=? AND horizon_days=?""",
                    (r["new_strategy_return_pct"], r["new_excess_return_pct"], r["new_hit"],
                     r["trade_date"], r["horizon_days"]),
                )
                updated += 1
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return {"backup_table": backup_table, "updated": updated, "reset_to_pending": reset}


def main() -> None:
    ap = argparse.ArgumentParser(description="按当前回测引擎重评推荐监控已评估的结果")
    ap.add_argument("--dry-run", action="store_true", help="只算、只打印对比,不写库")
    ap.add_argument("--backtest-days", type=int, default=500, help="单策略回测窗口(同每日任务,默认 500)")
    ap.add_argument("--db", default=config.DB_PATH)
    args = ap.parse_args()

    ro = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)
    rows = _load_rows(ro)
    ro.close()
    strategies = sorted({r["primary_strategy"] for r in rows})
    print(json.dumps({"已评估行数": len(rows), "策略": strategies}, ensure_ascii=False), flush=True)
    if not rows:
        return

    cache = _load_strategy_return_cache(backtest_days=args.backtest_days, strategies=frozenset(strategies))
    missing = [s for s in strategies if s not in cache]
    if missing:
        print(json.dumps({"回测失败的策略": missing}, ensure_ascii=False), flush=True)

    results = reevaluate(rows, cache, date.today().isoformat())
    print(json.dumps(summarize(results), ensure_ascii=False, indent=1), flush=True)

    if args.dry_run:
        print("dry-run:未写库")
        return
    if missing:
        raise SystemExit("有策略回测失败,未写库,停下")
    conn = sqlite3.connect(args.db, timeout=120, isolation_level=None)
    conn.execute("PRAGMA busy_timeout=60000")
    try:
        out = write(conn, results, f"{TABLE}_bak_{date.today().strftime('%Y%m%d')}")
    finally:
        conn.close()
    print(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    main()
