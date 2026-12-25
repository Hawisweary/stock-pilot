#!/usr/bin/env python3
"""市场状态历史标签整段重算(原始状态 → 确认后的状态)。默认只算不写,在内存副本里算。

2026-12-26 起确认从当天生效,不再倒填(D25);改口径前的历史要用它重算一次。

  python scripts/recompute_regime_persistence.py                                   # 只看会改几天
  python scripts/recompute_regime_persistence.py --apply --backup ../data/backups/regime_before.csv
  python scripts/recompute_regime_persistence.py --restore ../data/backups/regime_before.csv
"""
from __future__ import annotations

import argparse
import csv
import os
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import config
from services.market_regime import recompute_regime_persistence

COLS = ["regime", "regime_label", "regime_csi800", "regime_csi800_label", "regime_bucket_csi300", "regime_bucket_csi800",
        "regime_label_agreement", "regime_bucket_agreement", "regime_raw", "regime_csi800_raw", "regime_bucket_csi300_raw", "regime_bucket_csi800_raw"]
Q = f"SELECT trade_date, {', '.join(COLS)} FROM market_regime_daily ORDER BY trade_date"


def preview(conn: sqlite3.Connection) -> tuple[list, list]:
    """→ (改前, 改后)。在内存副本里算,不碰原库。"""
    mem = sqlite3.connect(":memory:")
    mem.execute(conn.execute("SELECT sql FROM sqlite_master WHERE name='market_regime_daily'").fetchone()[0])
    rows = conn.execute("SELECT * FROM market_regime_daily").fetchall()
    if rows:
        mem.executemany(f"INSERT INTO market_regime_daily VALUES ({','.join('?' * len(rows[0]))})", rows)
    before = mem.execute(Q).fetchall()
    recompute_regime_persistence(mem, days=1_000_000)
    return before, mem.execute(Q).fetchall()


def restore(conn: sqlite3.Connection, path: str) -> int:
    with open(path, newline="", encoding="utf-8") as f:
        rows = [[None if r[c] == "" else r[c] for c in COLS] + [r["trade_date"]] for r in csv.DictReader(f)]
    with conn:
        conn.executemany(f"UPDATE market_regime_daily SET {', '.join(c + '=?' for c in COLS)} WHERE trade_date=?", rows)
    return len(rows)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--db", default=config.DB_PATH)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--backup", help="--apply 时必填:改前的值存到哪")
    ap.add_argument("--restore", help="用这个 CSV 还原")
    a = ap.parse_args(argv)
    if a.apply and (not a.backup or os.path.exists(a.backup)):
        raise SystemExit("--apply 要给 --backup,而且文件不能已经存在")
    conn = sqlite3.connect(a.db, timeout=120) if a.apply or a.restore else sqlite3.connect(f"file:{a.db}?mode=ro", uri=True)
    if a.restore:
        print("已还原", restore(conn, a.restore), "天")
        return 0
    before, after = preview(conn)
    k300, k800 = 1 + COLS.index("regime"), 1 + COLS.index("regime_csi800")
    diff = [(x, y) for x, y in zip(before, after) if x[k300] != y[k300] or x[k800] != y[k800]]
    if before:
        print(f"共 {len(before)} 天({before[0][0]} ~ {before[-1][0]});要改 {len(diff)} 天,"
              f"其中中证 800 {sum(x[k800] != y[k800] for x, y in diff)} 天;最近一天 {'会变' if before[-1][1:] != after[-1][1:] else '不变'}")
    if not a.apply:
        print("只算没写")
        return 0
    os.makedirs(os.path.dirname(os.path.abspath(a.backup)), exist_ok=True)
    with open(a.backup, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["trade_date", *COLS])
        w.writerows(before)
    recompute_regime_persistence(conn, days=1_000_000)
    same = conn.execute(Q).fetchall() == after
    print(f"已写 {len(diff)} 天,改前的值在 {a.backup};和预演一致:{'是' if same else '否'}")
    return 0 if same else 1


if __name__ == "__main__":
    raise SystemExit(main())
