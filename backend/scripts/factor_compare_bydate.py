#!/usr/bin/env python3
"""只读:技术因子新值(ArcticDB factor_tech)vs SQLite 旧值,按日期拆开对比,找出旧值被别的东西覆盖的日子。

12/8 主机对比里 F016(60 日动量)新旧相关只有 0.38。开发机查到原因:因子合成预设
(`factor_merge_preset`,tech_multi_equal 等)分配新编号时只看 factor_registry,
内置技术因子 F016–F031 不在登记表里,于是合成因子拿到了 F016、F017… 这些编号,
在跑合成的那天把 SQLite 里同编号的技术因子值覆盖掉(值变成 F010–F013 的平均,0–25 左右)。

这里对每个因子按日期算截面相关,相关 < --bad 的日子算"被覆盖",
报告:全部相关、坏日子数和最近几天、去掉坏日子后的相关,以及合成因子登记了哪些编号。

用法:
  cd backend && python scripts/factor_compare_bydate.py --since 2026-06-01 --report ../data/logs/x.json
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import config  # noqa: E402
from services import arctic_store as st  # noqa: E402
from services import factor_panel as fp  # noqa: E402

FACTOR_TECH = "factor_tech"


def _corr(x: pd.Series, y: pd.Series):
    if len(x) < 3 or x.std() == 0 or y.std() == 0:
        return None
    return float(np.corrcoef(x, y)[0, 1])


def compare_by_date(old: pd.DataFrame, new: pd.DataFrame, factors, bad: float = 0.5, min_n: int = 100,
                    show: int = 10) -> dict:
    """old / new: index (trade_date, ts_code),列为因子。"""
    idx = old.index.intersection(new.index)
    out = {"both_rows": int(len(idx)), "factors": {}}
    for f in factors:
        if f not in old.columns or f not in new.columns:
            continue
        x, y = old[f].reindex(idx), new[f].reindex(idx)
        ok = x.notna() & y.notna()
        x, y = x[ok], y[ok]
        if x.empty:
            continue
        df = pd.DataFrame({"x": x, "y": y})
        per = {}
        for d, g in df.groupby(level="trade_date"):
            if len(g) >= min_n:
                per[str(d)[:10]] = _corr(g["x"], g["y"])
        bad_days = sorted(d for d, c in per.items() if c is not None and c < bad)
        keep = ~df.index.get_level_values("trade_date").strftime("%Y-%m-%d").isin(bad_days)
        c_all, c_good = _corr(df["x"], df["y"]), _corr(df["x"][keep], df["y"][keep])
        out["factors"][f] = {
            "both": int(len(df)),
            "days": len(per),
            "corr_all": round(c_all, 4) if c_all is not None else None,
            "bad_days": len(bad_days),
            "bad_recent": bad_days[-show:],
            "corr_without_bad": round(c_good, 4) if c_good is not None else None,
        }
    return out


def merge_registry(conn) -> list:
    """合成因子登记的编号里,和内置技术因子撞号的。"""
    try:
        rows = conn.execute(
            "SELECT factor_id, name FROM factor_registry WHERE category='合成' ORDER BY factor_id"
        ).fetchall()
    except sqlite3.OperationalError:
        return []
    return [[fid, name] for fid, name in rows if fid in fp.FACTOR_IDS]


def load_old(conn, factors, since: str) -> pd.DataFrame:
    codes = dict(conn.execute("SELECT id, code FROM stocks").fetchall())
    ph = ",".join("?" * len(factors))
    old = pd.read_sql(
        f"SELECT date, stock_id, factor_id, value FROM factor_values WHERE factor_id IN ({ph}) AND date >= ?",
        conn, params=[*factors, since],
    )
    tsc = dict(zip(codes.keys(), st.to_ts_codes([str(c) for c in codes.values()])))
    old["ts_code"] = old["stock_id"].map(tsc)
    old["trade_date"] = pd.to_datetime(old["date"])
    return old.pivot_table(index=["trade_date", "ts_code"], columns="factor_id", values="value", aggfunc="last")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--since", default="2026-06-01")
    ap.add_argument("--bad", type=float, default=0.5, help="某天截面相关低于这个就算被覆盖")
    ap.add_argument("--factors", default=",".join(fp.FACTOR_IDS))
    ap.add_argument("--sqlite", default=config.DB_PATH)
    ap.add_argument("--uri", default=None)
    ap.add_argument("--report", default=None)
    args = ap.parse_args(argv)
    factors = [f.strip() for f in args.factors.split(",") if f.strip()]

    conn = sqlite3.connect(f"file:{args.sqlite}?mode=ro", uri=True, timeout=30)
    try:
        old = load_old(conn, factors, args.since)
        collide = merge_registry(conn)
    finally:
        conn.close()
    lib = st.get_library(st.LIB_CN, uri=args.uri, create=False)
    new = lib.read(FACTOR_TECH, date_range=(pd.Timestamp(args.since), None), columns=factors).data

    r = compare_by_date(old, new, factors, bad=args.bad)
    r.update({"since": args.since, "bad_threshold": args.bad, "merge_ids_colliding": collide})
    print("[按日] " + json.dumps({"since": args.since, "both_rows": r["both_rows"],
                                  "合成因子撞号": collide}, ensure_ascii=False))
    for f, v in r["factors"].items():
        print(f"[按日] {f} " + json.dumps(v, ensure_ascii=False))
    if args.report:
        with open(args.report, "w", encoding="utf-8") as fh:
            json.dump(r, fh, ensure_ascii=False, indent=2)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
