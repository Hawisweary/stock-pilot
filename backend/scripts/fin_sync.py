#!/usr/bin/env python3
"""财报同步:ArcticDB 财报库 → SQLite financial_reports / financial_indicators。默认只预览,不写库。

    cd backend && ../venv-quant/bin/python scripts/fin_sync.py                         # 预览(默认最近 8 个报告期)
    cd backend && ../venv-quant/bin/python scripts/fin_sync.py --apply 20261220        # 备份后写库
    cd backend && ../venv-quant/bin/python scripts/fin_sync.py --restore 20261220
    cd backend && ../venv-quant/bin/python scripts/fin_sync.py --weekly                # 周度任务用:重新下载最近 4 期 → ArcticDB → SQLite

--weekly 每期重新下载(公司陆续披露、之后还会更正);新文件行数不到旧文件 90% 的不替换,算失败。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from db_util import connect_db  # noqa: E402
from services import fin_sync as fs  # noqa: E402

MIN_RATIO = 0.9


def refresh(periods: list[str]) -> dict:
    """重新下载 periods 的四类报表并合并进 ArcticDB(旧版本保留)。"""
    import arctic_import_fin as imp
    import pyarrow.parquet as pq
    import stage3_download as d3

    from services import arctic_store as st
    from services.tushare_adapter import _pro

    pro = _pro()
    staging = imp.DEFAULT_STAGING
    short = []
    for name, extra in d3.FIN_EXTRA.items():
        fn = getattr(pro, f"{name}_vip")
        probe = d3.call(fn, False, period="20231231")
        fields = ",".join(list(probe.columns) + [e for e in extra.split(",") if e and e not in probe.columns])
        for p in periods:
            path = staging / "fin" / name / f"{p}.parquet"
            df = d3.fetch_all(fn, False, period=p, fields=fields)
            old = pq.ParquetFile(path).metadata.num_rows if path.exists() else 0
            if df.empty and not old:
                continue  # 报告期刚结束,还没有公司披露
            if len(df) < MIN_RATIO * old:
                short.append(f"{name}/{p}:{len(df)}/{old}")
                continue
            d3.write_parquet(df, path)
    lib = st.get_library(st.LIB_CN, create=False)
    income, added = None, {}
    for name in imp.ORDER:
        r, merged = imp.import_statement(name, staging, lib, start=periods[0], end=periods[-1], income=income)
        income = merged if name == "income" else income
        added[name] = r.get("rows_after")
    return {"short": short, "arctic_rows": added}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--apply", metavar="TAG")
    g.add_argument("--restore", metavar="TAG")
    g.add_argument("--weekly", action="store_true")
    ap.add_argument("--periods", type=int, default=None, help="最近几个报告期(默认 8;--weekly 为 4)")
    a = ap.parse_args(argv)

    if a.restore:
        conn = connect_db(write=True)
        print(json.dumps(fs.restore(conn, a.restore), ensure_ascii=False))
        return 0
    periods = fs.recent_periods(a.periods or (4 if a.weekly else 8))
    out: dict = {"periods": f"{periods[0]}~{periods[-1]}"}
    if a.weekly:
        out.update(refresh(periods))
    conn = connect_db(write=True) if (a.apply or a.weekly) else connect_db(ro=True)
    rows = fs.build_rows(conn, periods, as_of=date.today())
    stats = fs.diff(conn, rows)
    if not a.weekly:
        for s in stats:
            print(f"{s['table']:<21} {s['period']} 写 {s['rows']} 行:新增 {s['new']} 行,补空 {s['filled']} 格,改动超过 1% {s['changed']} 格")
    if a.apply:
        out.update(fs.apply(conn, rows, a.apply))
    elif a.weekly:
        out.update(fs.write_rows(conn, rows))
        conn.commit()
        out.update(new=sum(s["new"] for s in stats), filled=sum(s["filled"] for s in stats), changed=sum(s["changed"] for s in stats))
    else:
        out["note"] = "预览,没有写库"
    conn.close()
    print(json.dumps(out, ensure_ascii=False))
    return 1 if out.get("short") else 0


if __name__ == "__main__":
    raise SystemExit(main())
