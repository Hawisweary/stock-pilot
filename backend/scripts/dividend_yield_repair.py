#!/usr/bin/env python3
"""估值快照里的股息率按 Tushare 原始数据(ArcticDB daily_basic)重写。默认只算不写。

背景(12/24 发现):① 单只抓取把"每 10 股派多少"当成每股,大了约 10 倍;② 每日任务把空的股息率(没分红)用旧值或行业中位数
填上。两处代码已改,这个脚本改已经写进 valuation_snapshots 的历史。

- 每行取不晚于快照日期、最多往前 --back 天的最近一条原始数据;原始为空 = 没分红 = 0;找不到原始数据的行写成空
- 只更新 dividend_yield、dividend_yield_ttm 两列,其它列不动
- --apply 才写库,写之前把要改的行(改前的值)存成 CSV,--restore CSV 可以还原

    ../venv-quant/bin/python scripts/dividend_yield_repair.py                 # 只读:有多少行要改
    ../venv-quant/bin/python scripts/dividend_yield_repair.py --apply --backup ../data/backups/dividend_before.csv
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

import numpy as np
import pandas as pd

import config

COLS = ["dividend_yield", "dividend_yield_ttm"]


def load_rows(conn: sqlite3.Connection) -> pd.DataFrame:
    from services.tushare_adapter import code_to_ts_code

    d = pd.read_sql_query(
        """SELECT v.id, s.code, COALESCE(s.market, 'A') AS market, v.as_of_date, v.source, v.dividend_yield, v.dividend_yield_ttm
           FROM valuation_snapshots v JOIN stocks s ON s.id = v.stock_id""", conn)
    ts = {k: code_to_ts_code(*k) for k in set(zip(d["code"], d["market"]))}
    d["ts_code"] = [ts[k] for k in zip(d["code"], d["market"])]
    d["day"] = pd.to_datetime(d["as_of_date"])
    d[COLS] = d[COLS].astype(float)
    return d


def right_values(rows: pd.DataFrame, raw: pd.DataFrame, back: int = 10) -> pd.DataFrame:
    """raw:列 day, ts_code, dv_ratio, dv_ttm(一天一行)。→ rows 加上 new_ 两列。"""
    r = raw.rename(columns={"dv_ratio": "new_dividend_yield", "dv_ttm": "new_dividend_yield_ttm"})
    new = ["new_" + c for c in COLS]
    r[new] = r[new].astype(float).fillna(0.0)
    return pd.merge_asof(rows.sort_values("day"), r.sort_values("day"), on="day", by="ts_code", tolerance=pd.Timedelta(days=back))


def changed(d: pd.DataFrame) -> pd.Series:
    out = pd.Series(False, index=d.index)
    for c in COLS:
        out |= ~np.isclose(d[c], d["new_" + c], atol=1e-4, rtol=0, equal_nan=True)
    return out


def write(conn: sqlite3.Connection, ids, ratio, ttm, chunk: int = 20000) -> int:
    val = lambda x: None if x is None or not np.isfinite(x) else float(x)  # noqa: E731
    ups = [(val(a), val(b), int(i)) for i, a, b in zip(ids, ratio, ttm)]
    for k in range(0, len(ups), chunk):
        with conn:
            conn.executemany("UPDATE valuation_snapshots SET dividend_yield=?, dividend_yield_ttm=? WHERE id=?", ups[k:k + chunk])
    return len(ups)


def main() -> None:
    ap = argparse.ArgumentParser(description="股息率历史修正")
    ap.add_argument("--db", default=config.DB_PATH)
    ap.add_argument("--back", type=int, default=10)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--backup", help="--apply 时必填:改前的值存到哪")
    ap.add_argument("--restore", help="用这个 CSV 还原")
    a = ap.parse_args()
    if a.restore:
        b = pd.read_csv(a.restore)
        conn = sqlite3.connect(a.db, timeout=60)
        print("已还原", write(conn, b["id"], b[COLS[0]], b[COLS[1]]), "行")
        return
    if a.apply and (not a.backup or os.path.exists(a.backup)):
        raise SystemExit("--apply 要给 --backup,而且文件不能已经存在")

    from services import arctic_store as st

    ro = sqlite3.connect(f"file:{a.db}?mode=ro", uri=True)
    rows = load_rows(ro)
    ro.close()
    raw = st.read_panel(st.BASIC, rows["day"].min() - pd.Timedelta(days=a.back + 5), rows["day"].max(), columns=["dv_ratio", "dv_ttm"],
                        lib=st.get_library(st.LIB_CN, create=False)).reset_index()
    raw.columns = ["day", "ts_code", *raw.columns[2:]]
    raw["day"] = raw["day"].astype(rows["day"].dtype)
    d = right_values(rows, raw, a.back)
    bad = d[changed(d)]
    old, new = d["dividend_yield"], d["new_dividend_yield"]
    last = d[d["day"] == d["day"].max()]
    print(json.dumps({
        "快照行数": len(d), "要改": len(bad), "找不到原始数据": int(new.isna().sum()),
        "原来大于0其实是0": int(((old > 0) & (new == 0)).sum()), "原来大了3倍以上": int(((new > 0) & (old > new * 3)).sum()),
        "最近一天": str(d["day"].max().date()), "最近一天要改": int(changed(last).sum()),
        "原始数据到": str(raw["day"].max().date())}, ensure_ascii=False))
    if not a.apply:
        print("只算没写")
        return
    os.makedirs(os.path.dirname(os.path.abspath(a.backup)), exist_ok=True)
    bad[["id", *COLS]].to_csv(a.backup, index=False)
    conn = sqlite3.connect(a.db, timeout=60)
    conn.execute("PRAGMA busy_timeout=60000")
    print("已写", write(conn, bad["id"], bad["new_dividend_yield"], bad["new_dividend_yield_ttm"]), "行,改前的值在", a.backup)


if __name__ == "__main__":
    main()
