#!/usr/bin/env python3
"""V5 技术面:SQLite 行情 vs ArcticDB 前复权行情算出来的档位差多少(只读)。

背景(2026-12-09):线上技术面读 SQLite stock_daily_quotes 全部历史,约四成股票近半年跨除权日是原始价或分段前复权,
均线 / MACD / 突破在除权日假跳。改为跟 AFR_LIVE_ENGINE 开关读 ArcticDB 前复权前,先看会有多少股票档位变化。

用法:cd backend && python scripts/tech_input_compare.py [--limit 0] [--report x.json]
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import config  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--limit", type=int, default=0, help="只看前 N 只(0 = 全部活跃股)")
    ap.add_argument("--report", default=None)
    args = ap.parse_args(argv)

    from services import batch_score_compute as bsc
    from services.technical_rule_engine import compute_technical_tier

    conn = sqlite3.connect(f"file:{config.DB_PATH}?mode=ro", uri=True)
    ids = [r[0] for r in conn.execute("SELECT id FROM stocks WHERE is_active=1 ORDER BY id")]
    conn.close()
    if args.limit:
        ids = ids[:args.limit]
    old_env = os.environ.get("AFR_LIVE_ENGINE")
    pairs, missing, lag = [], Counter(), Counter()
    for sid in ids:
        os.environ["AFR_LIVE_ENGINE"] = "sqlite"
        a = bsc._quotes_df_from_db(sid)
        os.environ["AFR_LIVE_ENGINE"] = "arctic"
        b = bsc._quotes_df_from_db(sid)
        if a is None or b is None:
            missing["sqlite" if a is None else "arctic"] += 1
            continue
        end = min(a.index[-1], b.index[-1])  # 两边最后日期不同(开发机)时截到同一天
        a, b = a[a.index <= end], b[b.index <= end]
        if len(a) < 20 or len(b) < 20:
            missing["short"] += 1
            continue
        pairs.append((compute_technical_tier(a)["final_technical_tier"], compute_technical_tier(b)["final_technical_tier"]))
    if old_env is None:
        os.environ.pop("AFR_LIVE_ENGINE", None)
    else:
        os.environ["AFR_LIVE_ENGINE"] = old_env
    n = len(pairs)
    moves = Counter(b - a for a, b in pairs)
    out = {"stocks": n, "missing": dict(missing),
           "same_tier_pct": round(100 * moves.get(0, 0) / n, 1) if n else None,
           "changed": n - moves.get(0, 0),
           "moves": {str(k): v for k, v in sorted(moves.items())},
           "old_dist": dict(sorted(Counter(a for a, _ in pairs).items())),
           "new_dist": dict(sorted(Counter(b for _, b in pairs).items()))}
    print(json.dumps(out, ensure_ascii=False))
    if args.report:
        Path(args.report).write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print("只读:未写库")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
