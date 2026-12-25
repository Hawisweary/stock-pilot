#!/usr/bin/env python3
"""质量合成因子 F032 写进 factor_values。每日任务调用;也用来一次补历史。默认只看不写。

    cd backend && ../venv-quant/bin/python scripts/quality_factor_daily.py                      # 预览最近 5 个交易日
    cd backend && ../venv-quant/bin/python scripts/quality_factor_daily.py --write              # 每日任务用:最近 5 天里缺的补上
    cd backend && ../venv-quant/bin/python scripts/quality_factor_daily.py --days 250 --write   # 一次补历史(其他因子也只留 250 天)

已经有值的日子跳过(--redo 才重算);历史值也只用当天已公布的财报。撤回:DELETE FROM factor_values WHERE factor_id='F032'。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from config import latest_trading_date  # noqa: E402
from db_util import connect_db  # noqa: E402
from services import quality_factor as qf  # noqa: E402


def pending(conn, days: int, last: str, redo: bool = False) -> list:
    dates = [r[0] for r in conn.execute(
        "SELECT DISTINCT trade_date FROM stock_daily_quotes WHERE close IS NOT NULL AND trade_date<=? ORDER BY trade_date DESC LIMIT ?", (last, days))]
    have = set() if redo or not dates else {r[0] for r in conn.execute(
        "SELECT DISTINCT date FROM factor_values WHERE factor_id=? AND date>=?", (qf.FACTOR_ID, min(dates)))}
    return sorted(set(dates) - have)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--days", type=int, default=5)
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--redo", action="store_true", help="已经有值的日子也重算")
    ap.add_argument("--staging", default=None, help="库里没有财报 / 历史名称时(开发机)用这个下载目录")
    a = ap.parse_args(argv)
    t0, last = time.time(), latest_trading_date()
    conn = connect_db(ro=True)
    try:
        todo = pending(conn, a.days, last, a.redo)
    finally:
        conn.close()
    out: dict = {"last": last, "todo": len(todo), "write": a.write}
    if todo:
        p = qf.for_days(todo, staging=a.staging)
        missing = sorted(set(todo) - set(p.index))
        n = p.notna().sum(axis=1)
        out.update(computed=len(p), stocks=[int(n.min()), int(n.max())] if len(n) else [], no_quotes=missing)
        if a.write and len(p):
            from services.factor_factory import init_factor_store

            init_factor_store().close()                     # 登记 F032(没有才加)
            conn = connect_db(write=True)
            try:
                r = qf.write(conn, p)
            finally:
                conn.close()
            out.update(days=r["days"], rows=r["rows"], thin=r["thin"])
        if last in missing or last in out.get("thin", []):
            print(json.dumps(out, ensure_ascii=False))
            print(f"{last} 没算出来(ArcticDB 缺当天行情,或有值的股票太少)", file=sys.stderr)
            return 1
    out["seconds"] = round(time.time() - t0, 1)
    print(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
