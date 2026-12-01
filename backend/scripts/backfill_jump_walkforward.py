#!/usr/bin/env python3
"""按日频口径逐日重算历史 Jump 标签,替换全样本标签 jump_model_v1(P15 研读补充)。

以前 market_regime_jump_daily 里 2023-07 至 2026-07 的标签是全样本拟合 + 整段解码出来的,
每天的标签都参考了之后的数据;Jump L2 矩阵和"规则 vs Jump"对照因此偏向 Jump。
本脚本对每一天:取截至当天的最近 560 个交易日特征,用当天之前的部分拟合,只预测当天
(与每日任务 sync_jump_regime_daily 相同),λ 只用当天及以前选出的值。

默认只算不写:
  cd backend && python scripts/backfill_jump_walkforward.py
确认后写入(会替换 jump_model_v1 的行),之后重建 Jump L2 矩阵:
  cd backend && python scripts/backfill_jump_walkforward.py --apply
  cd backend && python scripts/rebuild_matrix_with_jump_labels.py
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402
from services.regime_jump import backfill_jump_walkforward  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="写入 market_regime_jump_daily(默认只算不写)")
    ap.add_argument("--db", default=config.DB_PATH)
    args = ap.parse_args()

    if args.apply:
        conn = sqlite3.connect(args.db, timeout=300)
    else:
        conn = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)
    t0 = time.time()
    r = backfill_jump_walkforward(conn, apply=args.apply)
    conn.close()
    r.pop("rows", None)
    r["skipped"] = f"{len(r['skipped'])} 天" + (f"({r['skipped'][0]}…{r['skipped'][-1]})" if r["skipped"] else "")
    r["secs"] = round(time.time() - t0, 1)
    print(json.dumps(r, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
