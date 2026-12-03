"""阶段 2 · 把阶段 3 提前下载的 Tushare 日线原始数据导入 ArcticDB(D7 / P1)。

    python scripts/arctic_import_staging.py                      # 导入 daily / adj_factor / daily_basic
    python scripts/arctic_import_staging.py --check              # 只读盘点:ArcticDB 覆盖 vs 原始文件
    python scripts/arctic_import_staging.py --reconcile          # 只读对账:ArcticDB vs SQLite stock_daily_quotes

- 只写 ArcticDB(config.ARCTIC_URI),不写 SQLite;对账以只读方式打开 SQLite
- 可中断续传:原始文件里有、ArcticDB 里还没有的交易日才写(中间缺的日子也会补上)
- 每批(默认 250 天)一次写入,一批要么全写进去要么没写
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import config  # noqa: E402
from services import arctic_store as st  # noqa: E402

CN = ZoneInfo("Asia/Shanghai")
SETS = (st.DAILY, st.ADJ, st.BASIC)
DEFAULT_STAGING = Path(config.DATA_DIR) / "staging" / "tushare"
# 对账字段:SQLite 列 → (ArcticDB symbol, 列)
RECON_COLS = {
    "open": (st.DAILY, "open"), "high": (st.DAILY, "high"), "low": (st.DAILY, "low"), "close": (st.DAILY, "close"),
    "volume": (st.DAILY, "volume"), "amount": (st.DAILY, "amount"), "change_pct": (st.DAILY, "change_pct"),
    "turnover": (st.BASIC, "turnover_rate"),
}


def log(msg: str) -> None:
    print(f"{datetime.now(CN):%m-%d %H:%M:%S} {msg}", flush=True)


def staging_days(staging: Path, name: str, start: str | None, end: str | None) -> dict[str, Path]:
    files = {p.stem: p for p in (staging / name).glob("*.parquet")}
    return {d: p for d, p in sorted(files.items()) if (not start or d >= start) and (not end or d <= end)}


def stored_days(symbol: str, lib) -> set[str]:
    if not lib.has_symbol(symbol):
        return set()
    idx = lib.read(symbol, columns=[]).data.index
    return set(idx.get_level_values(0).unique().strftime("%Y%m%d"))


def import_set(name: str, staging: Path, lib, start=None, end=None, chunk_days: int = 250, uri=None) -> dict:
    t0 = time.time()
    files = staging_days(staging, name, start, end)
    have = stored_days(name, lib)
    todo = [d for d in files if d not in have]
    log(f"[{name}] 原始文件 {len(files)} 天 · 已在库 {len(have & set(files))} · 待写 {len(todo)}")
    conv = st.CONVERTERS[name]
    rows = appended = replaced = 0
    with st.writer_lock(name, uri=uri):
        for k in range(0, len(todo), chunk_days):
            batch = todo[k:k + chunk_days]
            raw = pd.concat([pd.read_parquet(files[d]) for d in batch], ignore_index=True)
            df = conv(raw)
            r = st.write_days(name, df, lib)
            rows += len(df)
            appended += r["appended_days"]
            replaced += r["replaced_days"]
            log(f"[{name}] {batch[0]} ~ {batch[-1]} · {len(df)} 行 · 进度 {k + len(batch)}/{len(todo)}")
        defrag = st.defragment(name, lib) if todo else False
    res = {"files": len(files), "written_days": len(todo), "appended_days": appended, "replaced_days": replaced,
           "rows": rows, "defragmented": defrag, "secs": round(time.time() - t0, 1)}
    log(f"[{name}] 完成 {res}")
    return res


def check(staging: Path, lib, start=None, end=None) -> int:
    """覆盖盘点:每个 symbol 的交易日、行数,与原始文件逐日行数比对。"""
    import pyarrow.parquet as pq

    bad = 0
    cal = staging / "trade_cal.parquet"
    if cal.exists():
        c = pd.read_parquet(cal)
        open_days = sorted(c.loc[c["is_open"].astype(int) == 1, "cal_date"].astype(str))
    else:
        open_days = []
    for name in SETS:
        files = staging_days(staging, name, start, end)
        if not lib.has_symbol(name):
            print(f"{name}: 库里还没有 · 原始文件 {len(files)} 天")
            bad += 1
            continue
        idx = lib.read(name, columns=[]).data.index
        counts = pd.Series(1, index=idx.get_level_values(0)).groupby(level=0).size()
        counts.index = counts.index.strftime("%Y%m%d")
        if start or end:
            counts = counts[(counts.index >= (start or "")) & (counts.index <= (end or "99999999"))]
        miss = [d for d in files if d not in counts.index]
        diff = []
        for d, p in files.items():
            if d in counts.index:
                # 原始文件可能有同代码重复行(导入时去重),按去重后的行数比
                n = pq.read_metadata(p).num_rows
                if n != counts[d]:
                    n = len(pd.read_parquet(p, columns=["ts_code"]).drop_duplicates())
                    if n != counts[d]:
                        diff.append((d, n, int(counts[d])))
        lo, hi = (counts.index.min(), counts.index.max()) if len(counts) else ("-", "-")
        gap = [d for d in open_days if lo <= d <= hi and d not in counts.index] if len(counts) else []
        print(f"{name}: {len(counts)} 天({lo} ~ {hi})· {int(counts.sum())} 行 · 原始文件 {len(files)} 天"
              f" · 未导入 {len(miss)}{f'(如 {miss[:3]})' if miss else ''}"
              f" · 行数不符 {len(diff)}{f'(如 {diff[:3]})' if diff else ''}"
              f" · 区间内缺交易日 {len(gap)}{f'(如 {gap[:3]})' if gap else ''}")
        bad += bool(miss or diff or gap)
    return bad


def classify_mismatch(col: str, x: np.ndarray, z: np.ndarray, qfq_ok: np.ndarray | None = None) -> np.ndarray:
    """把 SQLite(x)与 ArcticDB(z)的不符归类。返回每行的类别字符串数组。

    - rounded:SQLite 是 2 位小数(另一路数据源),差 ≤ 0.005
    - unit_x100:成交量 SQLite 存的是手(差 100 倍,取整到 1 手)
    - qfq:SQLite 的价格被改写成了前复权价(调用方算好 qfq_ok)
    - other:解释不了,要人工看
    """
    out = np.full(len(x), "other", dtype=object)
    with np.errstate(invalid="ignore"):
        out[np.abs(z - x) <= 0.005 + 1e-9] = "rounded"  # 2 位小数(含四舍五入边界)
        if col == "volume":
            out[np.abs(x * 100 - z) <= 100] = "unit_x100"  # 手(取整到 1 手)
    if qfq_ok is not None:
        out[qfq_ok & (out == "other")] = "qfq"
    out[np.isnan(x) & ~np.isnan(z)] = "sqlite_null"
    out[~np.isnan(x) & np.isnan(z)] = "arctic_null"
    return out


def qfq_explained(keys: pd.MultiIndex, sqlite_px: np.ndarray, raw_px: np.ndarray, lib) -> np.ndarray:
    """SQLite 价 / 原始价 是否等于 因子(当日)/ 因子(之后某日) —— 即被改写成以之后某天为基准的前复权价。"""
    ok = np.zeros(len(keys), dtype=bool)
    if len(keys) == 0:
        return ok
    codes = sorted(set(keys.get_level_values(1)))
    start = keys.get_level_values(0).min()
    adj = st.read_panel(st.ADJ, start=start, codes=codes, lib=lib)["adj_factor"]
    with np.errstate(divide="ignore", invalid="ignore"):
        # 被改写成以某日 T 为基准的前复权价:SQLite / 原始 = 因子(当日)/ 因子(T)→ 因子(T)= 因子(当日)× 原始 / SQLite
        target = adj.reindex(keys).to_numpy() * raw_px / sqlite_px
    # 每只股票每个不同的因子值最后出现在哪天;T 必须不早于当日
    a = adj.reset_index()
    last = a.groupby(["ts_code", "adj_factor"], sort=True)["trade_date"].max()
    rows = pd.DataFrame({"c": keys.get_level_values(1), "d": keys.get_level_values(0), "t": target})
    for c, g in rows.groupby("c", sort=False):
        if c not in last.index.get_level_values(0):
            continue
        u = last.loc[c]
        vals, lastd = u.index.to_numpy(dtype="float64"), u.to_numpy()
        t, d, pos = g["t"].to_numpy(), g["d"].to_numpy(), g.index.to_numpy()
        i = np.clip(np.searchsorted(vals, t), 1, max(len(vals) - 1, 1))
        hit = np.zeros(len(g), dtype=bool)
        for j in (i - 1, np.minimum(i, len(vals) - 1)):
            hit |= np.isclose(vals[j], t, rtol=2e-3) & (lastd[j] >= d)
        ok[pos] = hit
    return ok


def _sqlite_ro(path: str) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=30)


def reconcile(sqlite_path: str, lib, start=None, end=None, rtol: float = 1e-6, examples: int = 5) -> dict:
    """ArcticDB vs SQLite stock_daily_quotes:只比 ArcticDB 有数据的交易日。

    - both:两边都有的 (日, 股票),逐列比值(相对误差 rtol,另报宽松 1e-3 下仍不符的数量)
    - sqlite_only:SQLite 有、ArcticDB 没有(多为停牌占位行,单独数成交量为 0/空的)
    - arctic_only:ArcticDB 有、SQLite 没有(分 SQLite stocks 表里有没有这只股票)
    """
    conn = _sqlite_ro(sqlite_path)
    stocks = pd.read_sql("SELECT id, code FROM stocks", conn)
    id2ts = dict(zip(stocks["id"], st.to_ts_codes(stocks["code"])))
    known_ts = set(id2ts.values())
    days = sorted(stored_days(st.DAILY, lib))
    if start:
        days = [d for d in days if d >= start]
    if end:
        days = [d for d in days if d <= end]
    if not days:
        return {"error": "ArcticDB daily 没有数据"}
    years = sorted({d[:4] for d in days})
    tot = {"both": 0, "sqlite_only": 0, "sqlite_only_zero_vol": 0, "arctic_only": 0, "arctic_only_unknown_stock": 0}
    col_bad = {c: 0 for c in RECON_COLS}
    col_bad_loose = {c: 0 for c in RECON_COLS}
    col_cats: dict[str, dict[str, int]] = {c: {} for c in RECON_COLS}
    by_year, ex = {}, {c: [] for c in RECON_COLS}
    ex_sqlite_only, ex_arctic_only = [], []
    dayset = set(days)
    for y in years:
        ydays = [d for d in days if d[:4] == y]
        a0, a1 = ydays[0], ydays[-1]
        q = pd.read_sql(
            "SELECT stock_id, trade_date, open, high, low, close, volume, amount, change_pct, turnover "
            "FROM stock_daily_quotes WHERE trade_date BETWEEN ? AND ?",
            conn, params=(f"{a0[:4]}-{a0[4:6]}-{a0[6:]}", f"{a1[:4]}-{a1[4:6]}-{a1[6:]}"))
        q["ts_code"] = q["stock_id"].map(id2ts)
        q["trade_date"] = pd.to_datetime(q["trade_date"].str[:10])
        q = q[q["trade_date"].dt.strftime("%Y%m%d").isin(dayset)].dropna(subset=["ts_code"])
        q = q.drop_duplicates(["trade_date", "ts_code"]).set_index(["trade_date", "ts_code"])
        a = st.read_panel(st.DAILY, a0, a1, lib=lib)
        b = st.read_panel(st.BASIC, a0, a1, columns=["turnover_rate"], lib=lib)
        a = a.join(b, how="left")
        both = q.index.intersection(a.index)
        s_only = q.index.difference(a.index)
        a_only = a.index.difference(q.index)
        zero = q.loc[s_only, "volume"].fillna(0).eq(0).sum() if len(s_only) else 0
        unk = sum(1 for t in a_only.get_level_values(1) if t not in known_ts)
        yb = {"both": len(both), "sqlite_only": len(s_only), "sqlite_only_zero_vol": int(zero),
              "arctic_only": len(a_only), "arctic_only_unknown_stock": unk, "col_mismatch": {}}
        qs, as_ = q.loc[both], a.loc[both]
        for scol, (_sym, acol) in RECON_COLS.items():
            x, z = qs[scol].to_numpy(dtype="float64"), as_[acol].to_numpy(dtype="float64")
            nan_x, nan_z = np.isnan(x), np.isnan(z)
            strict = ~(np.isclose(x, z, rtol=rtol, atol=1e-9) | (nan_x & nan_z))
            loose = ~(np.isclose(x, z, rtol=1e-3, atol=1e-6) | (nan_x & nan_z))
            n = int(strict.sum())
            col_bad[scol] += n
            col_bad_loose[scol] += int(loose.sum())
            if not n:
                continue
            idx = np.flatnonzero(strict)
            qok = qfq_explained(both[idx], x[idx], z[idx], lib) if scol in st.PRICE_COLS else None
            cats = classify_mismatch(scol, x[idx], z[idx], qok)
            vc = pd.Series(cats).value_counts().to_dict()
            yb["col_mismatch"][scol] = vc
            for c, k in vc.items():
                col_cats[scol][c] = col_cats[scol].get(c, 0) + int(k)
            for j in np.flatnonzero(cats == "other")[: max(0, examples - len(ex[scol]))]:
                i = idx[j]
                d, t = both[i]
                ex[scol].append([d.strftime("%Y%m%d"), t, None if nan_x[i] else float(x[i]),
                                 None if nan_z[i] else float(z[i])])
        for k in tot:
            tot[k] += yb[k]
        for d, t in list(s_only[: max(0, examples - len(ex_sqlite_only))]):
            ex_sqlite_only.append([d.strftime("%Y%m%d"), t])
        for d, t in list(a_only[: max(0, examples - len(ex_arctic_only))]):
            ex_arctic_only.append([d.strftime("%Y%m%d"), t])
        by_year[y] = yb
        log(f"[对账] {y}: 两边都有 {yb['both']} · 仅 SQLite {yb['sqlite_only']}(其中成交量 0/空 {yb['sqlite_only_zero_vol']})"
            f" · 仅 ArcticDB {yb['arctic_only']}(其中 SQLite 无此股 {unk}) · 不符 {yb['col_mismatch'] or '无'}")
    conn.close()
    unexplained = {c: v.get("other", 0) for c, v in col_cats.items()}
    return {"days": len(days), "range": [days[0], days[-1]], **tot, "col_mismatch": col_bad,
            "col_mismatch_loose_1e-3": col_bad_loose, "col_mismatch_by_kind": col_cats,
            "unexplained": unexplained, "examples_unexplained": ex,
            "examples_sqlite_only": ex_sqlite_only, "examples_arctic_only": ex_arctic_only, "by_year": by_year}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--staging", default=str(DEFAULT_STAGING))
    ap.add_argument("--uri", default=None, help="默认 config.ARCTIC_URI")
    ap.add_argument("--sets", default=",".join(SETS))
    ap.add_argument("--start", default=None, help="YYYYMMDD")
    ap.add_argument("--end", default=None, help="YYYYMMDD")
    ap.add_argument("--chunk-days", type=int, default=250)
    ap.add_argument("--snapshot", default=None, help="导入后打快照(名字)")
    ap.add_argument("--check", action="store_true", help="只读盘点")
    ap.add_argument("--reconcile", action="store_true", help="只读对账 SQLite")
    ap.add_argument("--sqlite", default=config.DB_PATH)
    ap.add_argument("--report", default=None, help="对账结果另存 JSON")
    a = ap.parse_args()

    staging = Path(a.staging)
    lib = st.get_library(uri=a.uri)
    log(f"ArcticDB {a.uri or config.ARCTIC_URI} · 原始文件 {staging}")
    if a.check:
        return 1 if check(staging, lib, a.start, a.end) else 0
    if a.reconcile:
        r = reconcile(a.sqlite, lib, a.start, a.end)
        summary = {k: v for k, v in r.items() if k != "by_year"}
        print(json.dumps(summary, ensure_ascii=False, indent=1))
        if a.report:
            Path(a.report).write_text(json.dumps(r, ensure_ascii=False, indent=1))
        return 0
    sets = [s.strip() for s in a.sets.split(",") if s.strip()]
    bad = [s for s in sets if s not in SETS]
    if bad:
        print(f"未知数据集 {bad},可选 {SETS}")
        return 2
    t0 = time.time()
    res = {s: import_set(s, staging, lib, a.start, a.end, a.chunk_days, a.uri) for s in sets}
    if a.snapshot:
        st.snapshot(a.snapshot, lib)
        log(f"已打快照 {a.snapshot}")
    log(f"全部完成 · {json.dumps(res, ensure_ascii=False)} · {time.time() - t0:.0f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
