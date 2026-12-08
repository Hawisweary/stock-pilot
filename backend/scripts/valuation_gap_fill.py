#!/usr/bin/env python3
"""估值快照补缺:最近 N 个交易日里 valuation_snapshots 不到 --min-rows 行的日子,按交易日向 Tushare 补拉。

背景:每日任务同步行情那一刻 Tushare daily_basic 可能还没发布,当天估值快照会拉到 0 行(主机 12/7、12/8)。
每日任务的补拉修复只管当天;以前缺的日子要靠这个脚本补。

- 交易日从本地 stock_daily_quotes 取(当天行情 ≥ --min-quote-rows 行才算),不联网
- --dry-run:只列出缺的日子,不联网、不写库
- 不加 --dry-run:每个缺的日子发 1 次 daily_basic 请求(最多 --max-fill 天),
  最近的日子优先,按 (stock_id, as_of_date) UPSERT —— 只更新 Tushare 给的这些列,同一行的其它列不动
  (不用 INSERT OR REPLACE:那会删掉整行重插,清掉 peg_ratio 等别处写的列)

用法:
  ../venv-quant/bin/python scripts/valuation_gap_fill.py --dry-run
  ../venv-quant/bin/python scripts/valuation_gap_fill.py
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import config

COLS = (
    "pe_ttm", "pb", "market_cap", "dividend_yield", "source", "ps_ratio", "pe", "turnover_rate",
    "turnover_rate_f", "volume_ratio", "dividend_yield_ttm", "total_share", "float_share", "free_share",
    "limit_status",
)
# fetch_market_daily_basic 返回字段名 → 表列名(其余同名)
_FIELD = {"ps_ratio": "ps_ttm"}


def find_gaps(conn: sqlite3.Connection, days: int, min_rows: int, min_quote_rows: int) -> list[dict]:
    trade_dates = [
        r[0]
        for r in conn.execute(
            """SELECT trade_date FROM stock_daily_quotes GROUP BY trade_date
               HAVING COUNT(*) >= ? ORDER BY trade_date DESC LIMIT ?""",
            (min_quote_rows, days),
        ).fetchall()
    ]
    counts = dict(
        conn.execute(
            f"""SELECT as_of_date, COUNT(*) FROM valuation_snapshots
                WHERE as_of_date IN ({",".join("?" * len(trade_dates))}) GROUP BY as_of_date""",
            trade_dates,
        ).fetchall()
    ) if trade_dates else {}
    return [
        {"date": d, "rows": counts.get(d, 0)}
        for d in sorted(trade_dates)
        if counts.get(d, 0) < min_rows
    ]


def load_ts_to_id(conn: sqlite3.Connection) -> dict[str, int]:
    from services.tushare_adapter import code_to_ts_code

    return {
        code_to_ts_code(code, market): sid
        for sid, code, market in conn.execute(
            "SELECT id, code, COALESCE(market,'A') FROM stocks WHERE is_active=1"
        ).fetchall()
    }


def build_rows(data: dict, ts_to_id: dict[str, int], as_of: str) -> list[tuple]:
    rows = []
    for ts_code, v in data.items():
        sid = ts_to_id.get(ts_code)
        if not sid:
            continue
        vals = ["tushare" if c == "source" else v.get(_FIELD.get(c, c)) for c in COLS]
        rows.append((sid, as_of, *vals))
    return rows


def upsert(conn: sqlite3.Connection, rows: list[tuple]) -> None:
    sets = ", ".join(f"{c}=excluded.{c}" for c in COLS)
    conn.executemany(
        f"""INSERT INTO valuation_snapshots (stock_id, as_of_date, {", ".join(COLS)})
            VALUES ({", ".join("?" * (len(COLS) + 2))})
            ON CONFLICT(stock_id, as_of_date) DO UPDATE SET {sets}""",
        rows,
    )


def main() -> None:
    ap = argparse.ArgumentParser(description="估值快照补缺")
    ap.add_argument("--days", type=int, default=60, help="检查最近多少个交易日(默认 60)")
    ap.add_argument("--min-rows", type=int, default=1000, help="快照不到这么多行算缺(默认 1000,同每日任务补拉)")
    ap.add_argument("--min-quote-rows", type=int, default=4000, help="当天行情至少这么多行才算交易日(默认 4000)")
    ap.add_argument("--max-fill", type=int, default=10, help="最多补几天(= 最多发几次 Tushare 请求,默认 10)")
    ap.add_argument("--dry-run", action="store_true", help="只列出缺的日子,不联网、不写库")
    ap.add_argument("--db", default=config.DB_PATH)
    args = ap.parse_args()

    ro = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)
    gaps = find_gaps(ro, args.days, args.min_rows, args.min_quote_rows)
    ro.close()
    print(json.dumps({"检查交易日数": args.days, "缺的日子": gaps}, ensure_ascii=False), flush=True)
    if args.dry_run or not gaps:
        print("dry-run:未联网、未写库" if args.dry_run else "没有缺的日子")
        return

    todo = sorted(gaps, key=lambda g: g["date"], reverse=True)[: args.max_fill]  # 最近的优先
    if len(gaps) > len(todo):
        print(json.dumps({"超过 --max-fill,本次只补": [g["date"] for g in todo]}, ensure_ascii=False), flush=True)

    from services.tushare_adapter import fetch_market_daily_basic

    conn = sqlite3.connect(args.db, timeout=120)
    conn.execute("PRAGMA busy_timeout=60000")
    try:
        ts_to_id = load_ts_to_id(conn)
        result = []
        for g in todo:
            d = g["date"]
            data = fetch_market_daily_basic(d.replace("-", ""))  # 网络请求在写事务外
            rows = build_rows(data, ts_to_id, d)
            if rows:
                upsert(conn, rows)
                conn.commit()
            after = conn.execute("SELECT COUNT(*) FROM valuation_snapshots WHERE as_of_date=?", (d,)).fetchone()[0]
            result.append({"date": d, "before": g["rows"], "tushare": len(data), "written": len(rows), "after": after})
            print(json.dumps(result[-1], ensure_ascii=False), flush=True)
    finally:
        conn.close()
    short = [r["date"] for r in result if r["after"] < args.min_rows]
    print(json.dumps({"补了": len(result), "补完仍不足": short}, ensure_ascii=False))


if __name__ == "__main__":
    main()
