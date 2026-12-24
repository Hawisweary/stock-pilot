"""P2 技术因子回算 → ArcticDB(D7 第 2 批)。只写 ArcticDB,不写 SQLite,不改任何读取方。

    python scripts/arctic_factor_backfill.py --snapshot-sqlite sqlite_factor_values_20261205   # 先把 SQLite 旧因子值整表留底
    python scripts/arctic_factor_backfill.py --snapshot factor_tech_v2_20261205                # 回算全部历史并打快照
    python scripts/arctic_factor_backfill.py --check                                            # 只读盘点
    python scripts/arctic_factor_backfill.py --compare-sqlite --report x.json                   # 只读:新值 vs SQLite 旧值

- 输入:ArcticDB cn_market 的 daily(原始价)+ adj_factor + daily_basic.turnover_rate,全部股票(含已退市,不再有幸存者偏差)
- 计算:services/factor_panel.compute_panel(定义同现有逐股写法;F023 / F031 用标准 Wilder ADX,v2)
- 价格:前复权(以每只股票最后一个因子为基准);F028 用 px_scale 换成当天价格口径,历史值不随以后的除权变化
- 输出 symbol `factor_tech`:索引 (trade_date, ts_code),每列一个因子(float64);整表重写;metadata 记版本
- `--snapshot-sqlite NAME`:SQLite factor_values 整表(只读)→ ArcticDB symbol NAME,列 stock_id、ts_code、factor_id、value
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import config  # noqa: E402
from services import arctic_store as st  # noqa: E402
from services import factor_panel as fp  # noqa: E402

CN = ZoneInfo("Asia/Shanghai")
FACTOR_TECH = "factor_tech"
META = {"version": fp.ADX_VERSION, "adx": "wilder14", "price": "qfq(每只股票最后一个因子为基准)",
        "f028": "当天价格口径(px_scale)", "universe": "ArcticDB daily 全部股票(含退市)",
        "definitions": "services/factor_panel.py"}


def log(msg: str) -> None:
    print(f"{datetime.now(CN):%m-%d %H:%M:%S} {msg}", flush=True)


def load_inputs(lib, start=None, end=None, codes=None) -> pd.DataFrame:
    """daily 原始价 + 复权因子 + 换手 → compute_panel 的输入(code = ts_code)。"""
    raw = st.read_panel(st.DAILY, start, end, codes=codes, columns=["open", "high", "low", "close", "volume"], lib=lib)
    adj = st.read_panel(st.ADJ, start, end, codes=codes, columns=["adj_factor"], lib=lib)["adj_factor"]
    basic = st.read_panel(st.BASIC, start, end, codes=codes, columns=["turnover_rate"], lib=lib)["turnover_rate"]
    f = adj.reindex(raw.index)
    last = f.groupby(level="ts_code").transform("last")         # 区间内每只股票最后一个因子
    q = f / last
    df = raw.copy()
    for c in ("open", "high", "low", "close"):
        df[c] = df[c] * q
    df["px_scale"] = 1.0 / q                                     # 当天原始价 / 复权价
    df["turnover"] = basic.reindex(raw.index)
    df = df[f.notna()].reset_index().rename(columns={"ts_code": "code"})
    return df


def build(lib, start=None, end=None, chunk: int = 400, stage_to: str | None = None) -> tuple[pd.DataFrame | None, dict]:
    """按每批 chunk 只股票分开读、分开算(股票之间互不依赖,结果与一次算完相同),压低内存峰值。

    stage_to 给了目录:每批算完写成该目录下的 parquet,最后由 write() 按年份读回、排序、顺序追加进 ArcticDB,
    内存里只留一批 / 一年;返回的 panel 为 None。不给(--dry-run / 测试):拼成一张表返回。
    (ArcticDB 7.1.1 的 stage + sort_and_finalize 对这种两级索引会报 E_ASSERTION_FAILURE,所以不用它。)
    """
    t0 = time.time()
    all_codes = sorted(st.read_panel(st.DAILY, start, end, columns=["close"], lib=lib)
                       .index.get_level_values(1).unique())
    parts, n_in, n_out, read_s, comp_s = [], 0, 0, 0.0, 0.0
    non_null = dict.fromkeys(fp.FACTOR_IDS, 0)
    days, lo, hi = set(), None, None
    for k in range(0, len(all_codes), chunk):
        t = time.time()
        df = load_inputs(lib, start, end, codes=all_codes[k:k + chunk])
        read_s += time.time() - t
        t = time.time()
        n_in += len(df)
        part = fp.compute_panel(df).astype({c: "float64" for c in fp.FACTOR_IDS})
        del df
        part = part.rename(columns={"code": "ts_code"}).set_index(["trade_date", "ts_code"]).sort_index()
        comp_s += time.time() - t
        n_out += len(part)
        for c in fp.FACTOR_IDS:
            non_null[c] += int(part[c].notna().sum())
        d = part.index.get_level_values(0)
        if len(d):
            days.update(d.unique())
            lo = d.min() if lo is None else min(lo, d.min())
            hi = d.max() if hi is None else max(hi, d.max())
        if stage_to:
            part.reset_index().to_parquet(os.path.join(stage_to, f"part_{k:06d}.parquet"), index=False)
        else:
            parts.append(part)
    panel = None
    if not stage_to:
        panel = pd.concat(parts).sort_index() if parts else pd.DataFrame(columns=fp.FACTOR_IDS)
    info = {"input_rows": n_in, "rows": n_out, "stocks": len(all_codes), "days": len(days),
            "range": [str(lo.date()), str(hi.date())] if lo is not None else [], "non_null": non_null,
            "read_secs": round(read_s, 1), "compute_secs": round(comp_s, 1), "secs": round(time.time() - t0, 1)}
    return panel, info


def write(panel: pd.DataFrame | None, lib, uri=None, snapshot_name=None, parts_dir: str | None = None) -> None:
    """panel 为 None:把 build(stage_to=parts_dir) 写下的各批 parquet 按年份读回、排序、顺序追加(第一年 write)。"""
    import pyarrow.dataset as ds

    meta = {**META, "written_at": datetime.now(CN).isoformat(timespec="seconds")}
    from services.factor_snapshot import compare_symbol, take_symbol

    with st.writer_lock(FACTOR_TECH, uri=uri):
        before = take_symbol(lib, FACTOR_TECH)               # 旧值先钉住,存不成就不写
        if panel is not None:
            lib.write(FACTOR_TECH, panel, metadata=meta, prune_previous_versions=True)
        else:
            dset = ds.dataset(parts_dir, format="parquet")
            years = sorted({t.year for t in dset.to_table(columns=["trade_date"]).column(0).to_pandas().unique()})
            first = True
            for y in years:
                flt = (ds.field("trade_date") >= pd.Timestamp(f"{y}-01-01")) & (ds.field("trade_date") < pd.Timestamp(f"{y + 1}-01-01"))
                part = dset.to_table(filter=flt).to_pandas().set_index(["trade_date", "ts_code"]).sort_index()
                if first:
                    lib.write(FACTOR_TECH, part, metadata=meta, prune_previous_versions=True)
                    first = False
                else:
                    lib.append(FACTOR_TECH, part, prune_previous_versions=True)
            st.defragment(FACTOR_TECH, lib)
            lib.write_metadata(FACTOR_TECH, meta, prune_previous_versions=True)  # 合并数据段的新版本不带元数据
    if before:
        r = compare_symbol(lib, FACTOR_TECH, before)
        log(f"和重算前({before})对比:" + ("差得多的 " + json.dumps({c: r["factors"][c] for c in r["flagged"]}, ensure_ascii=False)
                                    if r["flagged"] else "没有差得多的因子")
            + f";退回:python scripts/factor_snapshot.py restore {before} --apply")
    if snapshot_name:
        if snapshot_name in lib.list_snapshots():
            log(f"快照 {snapshot_name} 已存在,不重打")
        else:
            lib.snapshot(snapshot_name)
            log(f"已打快照 {snapshot_name}")


def check(lib) -> int:
    if not lib.has_symbol(FACTOR_TECH):
        print(f"ArcticDB 里还没有 {FACTOR_TECH}")
        return 1
    meta = lib.read_metadata(FACTOR_TECH).metadata or {}
    d = st.read_panel(st.DAILY, columns=["close"], lib=lib)
    f = lib.read(FACTOR_TECH).data
    last = f.index.get_level_values(0).max()
    fl = f.xs(last, level=0)
    bad = int(len(f) > len(d))
    print(f"{FACTOR_TECH} · 版本 {meta.get('version')} · {len(f)} 行(日线 {len(d)} 行)· "
          f"{f.index.get_level_values(0).min().date()} ~ {last.date()} · {f.index.get_level_values(1).nunique()} 只")
    print(f"  日线末日 {d.index.get_level_values(0).max().date()} · 因子末日 {last.date()} · 末日有因子的股票 {int(fl['F009'].notna().sum())} 只")
    print("  末日非空:" + " ".join(f"{c}:{int(fl[c].notna().sum())}" for c in fp.FACTOR_IDS))
    stale = d.index.get_level_values(0).max() != last
    return 1 if (bad or stale) else 0


def snapshot_sqlite(name: str, lib, sqlite_path: str, uri=None) -> dict:
    """SQLite factor_values 整表只读导出到 ArcticDB(旧值留底,回算后对比用)。"""
    if lib.has_symbol(name):
        log(f"{name} 已存在,不覆盖")
        return {"skipped": True}
    t0 = time.time()
    conn = sqlite3.connect(f"file:{sqlite_path}?mode=ro", uri=True, timeout=30)
    rows, fids, lo, hi = 0, set(), None, None
    try:
        codes = dict(conn.execute("SELECT id, code FROM stocks").fetchall())
        tsc = dict(zip(codes.keys(), st.to_ts_codes([str(c) for c in codes.values()])))
        dates = [r[0] for r in conn.execute("SELECT DISTINCT date FROM factor_values ORDER BY date")]
        with st.writer_lock(name, uri=uri):
            # 按日期分段(每段约 200 万行)顺序追加:索引按日期递增,内存只占一段
            step = max(1, int(2_000_000 / max(1, conn.execute("SELECT COUNT(*) FROM factor_values").fetchone()[0]
                                                 / max(1, len(dates)))))
            for k in range(0, len(dates), step):
                seg = dates[k:k + step]
                df = pd.read_sql("SELECT date, stock_id, factor_id, value FROM factor_values WHERE date BETWEEN ? AND ?",
                                 conn, params=[seg[0], seg[-1]])
                df["trade_date"] = pd.to_datetime(df.pop("date"))
                df["ts_code"] = df["stock_id"].map(tsc).fillna("")
                df["value"] = df["value"].astype("float64")
                df = df.set_index(["trade_date", "ts_code"]).sort_index()
                if rows == 0:
                    lib.write(name, df, metadata={"source": "SQLite factor_values 整表",
                                                  "exported_at": datetime.now(CN).isoformat(timespec="seconds")})
                else:
                    lib.append(name, df)
                rows += len(df)
                fids.update(df["factor_id"].unique())
                lo = lo or seg[0]
                hi = seg[-1]
            if rows:
                st.defragment(name, lib)
    finally:
        conn.close()
    res = {"rows": rows, "factors": len(fids), "range": [lo, hi], "secs": round(time.time() - t0, 1)}
    log(f"已导出 {name} {res}")
    return res


def compare_sqlite(lib, sqlite_path: str, since: str | None = None) -> dict:
    """新值(factor_tech)vs SQLite 旧值,按因子:重叠数、相同比例(差 ≤0.005,旧值只存 2 位小数)、相关、只一边有。
    F023 / F031 定义已改(v2),仅供参考。"""
    conn = sqlite3.connect(f"file:{sqlite_path}?mode=ro", uri=True, timeout=30)
    try:
        codes = dict(conn.execute("SELECT id, code FROM stocks").fetchall())
        ph = ",".join("?" * len(fp.FACTOR_IDS))
        sql = f"SELECT date, stock_id, factor_id, value FROM factor_values WHERE factor_id IN ({ph})"
        args = list(fp.FACTOR_IDS)
        if since:
            sql += " AND date >= ?"
            args.append(since)
        old = pd.read_sql(sql, conn, params=args)
    finally:
        conn.close()
    tsc = dict(zip(codes.keys(), st.to_ts_codes([str(c) for c in codes.values()])))
    old["ts_code"] = old["stock_id"].map(tsc)
    old["trade_date"] = pd.to_datetime(old["date"])
    old = old.pivot_table(index=["trade_date", "ts_code"], columns="factor_id", values="value", aggfunc="last")
    new = lib.read(FACTOR_TECH, date_range=(pd.Timestamp(since) if since else None, None)).data
    idx = old.index.intersection(new.index)
    out = {"since": since, "old_rows": len(old), "new_rows": len(new), "both_rows": len(idx), "factors": {}}
    for f in fp.FACTOR_IDS:
        if f not in old.columns:
            continue
        x, y = old[f].reindex(idx), new[f].reindex(idx)
        ok = x.notna() & y.notna()
        if not ok.any():
            continue
        d = (x[ok] - y[ok]).abs()
        corr = float(np.corrcoef(x[ok], y[ok])[0, 1]) if x[ok].std() > 0 and y[ok].std() > 0 else None
        # SQLite factor_values 存的是 round(值, 2)(factor_factory._upsert_factor),按 2 位小数比
        out["factors"][f] = {"both": int(ok.sum()), "same": round(float((d <= 0.005 + 1e-6).mean()), 4),
                             "corr": round(corr, 4) if corr is not None else None,
                             "old_only": int((x.notna() & y.isna()).sum()), "new_only": int((x.isna() & y.notna()).sum())}
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--uri", default=None, help="默认 config.ARCTIC_URI")
    ap.add_argument("--start", default=None)
    ap.add_argument("--end", default=None)
    ap.add_argument("--snapshot", default=None, help="回算写入后打快照(名字)")
    ap.add_argument("--snapshot-sqlite", default=None, help="把 SQLite factor_values 整表导出到 ArcticDB 的这个 symbol")
    ap.add_argument("--dry-run", action="store_true", help="只算不写")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--compare-sqlite", action="store_true")
    ap.add_argument("--since", default=None, help="对比起始日 YYYY-MM-DD")
    ap.add_argument("--sqlite", default=config.DB_PATH)
    ap.add_argument("--report", default=None)
    args = ap.parse_args(argv)

    lib = st.get_library(st.LIB_CN, uri=args.uri, create=False)
    log(f"ArcticDB {args.uri or config.ARCTIC_URI}")
    if args.check:
        return check(lib)
    if args.compare_sqlite:
        r = compare_sqlite(lib, args.sqlite, args.since)
        print("[对比] " + json.dumps({k: v for k, v in r.items() if k != "factors"}, ensure_ascii=False))
        for f, v in r["factors"].items():
            print(f"[对比] {f} " + json.dumps(v, ensure_ascii=False))
        if args.report:
            with open(args.report, "w", encoding="utf-8") as fh:
                json.dump(r, fh, ensure_ascii=False, indent=2)
        return 0
    if args.snapshot_sqlite:
        r = snapshot_sqlite(args.snapshot_sqlite, lib, args.sqlite, args.uri)
        print(json.dumps(r, ensure_ascii=False))
        return 0
    import tempfile

    with tempfile.TemporaryDirectory(prefix="factor_tech_") as tmp:
        panel, info = build(lib, args.start, args.end, stage_to=None if args.dry_run else tmp)
        log(f"回算 {json.dumps({k: v for k, v in info.items() if k != 'non_null'}, ensure_ascii=False)}")
        if args.dry_run:
            log("全部完成 · 未写库(--dry-run)")
        else:
            write(panel, lib, args.uri, args.snapshot, parts_dir=tmp)
            log(f"全部完成 · 已写 {FACTOR_TECH} {info['rows']} 行")
    if args.report:
        with open(args.report, "w", encoding="utf-8") as fh:
            json.dump(info, fh, ensure_ascii=False, indent=2)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
