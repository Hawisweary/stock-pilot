"""重算因子历史之前先留底,算完对比新旧,出错能退回(重构清单 P2 第 5 条、D16 第 4 条)。

    snap = take(conn, ["F901"], "重新合成")       # 旧值 + 登记 / 权重 / 公式 + 代码版本 → 文件;没有旧值返回 None
    ...重算...
    report = compare(conn, snap)                  # 新旧对比,写回留底里;差得多的标出来

- SQLite factor_values:存在数据库旁边的 factor_snapshots/<编号>/(values.parquet + meta.json),不占主库、不拿写锁。
  写完读回核对过才算数;留底失败直接抛错,重算不会开始
- ArcticDB(factor_tech 这类整表重写的):用它自带的快照,只钉住那一张表的旧版本
- 只管"重算已有的历史"。每日任务写当天的值不留底(量大,而且当天的值本来就会重写)
- 列表、对比、退回:scripts/factor_snapshot.py
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import sqlite3
import subprocess
from datetime import datetime, timedelta
from pathlib import Path
from typing import Iterable, Optional
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)
CN = ZoneInfo("Asia/Shanghai")
COLS = ["stock_id", "date", "factor_id", "value", "rank"]
DEFS = {"factor_registry": "factor_id", "factor_combinations": "output_factor_id", "factor_expressions": "factor_id"}
RANK_CORR_MIN, DAY_CORR_MIN, LOST_MAX = 0.95, 0.8, 0.01             # 每天排名相关:中位数低于 0.95,或有哪天低于 0.8 → 标出
SAME_TOL = 0.005 + 1e-9                                             # factor_values 只存 2 位小数
ARCTIC_PREFIX = "before_"


def root(conn: sqlite3.Connection) -> Path:
    f = next((r[2] for r in conn.execute("PRAGMA database_list") if r[1] == "main"), "")
    if not f:
        raise RuntimeError("内存库没有地方放留底")
    return Path(f).parent / "factor_snapshots"


def _has(conn, table: str) -> bool:
    return bool(conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone())


def _rows(conn, ids: list[str], since: Optional[str], until: Optional[str]) -> pd.DataFrame:
    q = f"SELECT {','.join(COLS)} FROM factor_values WHERE factor_id IN ({','.join('?' * len(ids))}) AND date >= ? AND date <= ?"
    cur = conn.execute(q, (*ids, since or "", until or "9999"))
    df = pd.DataFrame([tuple(r) for r in cur], columns=COLS)
    df["value"], df["rank"] = df["value"].astype("float64"), df["rank"].astype("float64")
    return df.sort_values(["factor_id", "date", "stock_id"], ignore_index=True)


def _definitions(conn, ids: list[str]) -> dict:
    out = {}
    for t, key in DEFS.items():
        if _has(conn, t):
            cols = [r[1] for r in conn.execute(f"PRAGMA table_info({t})")]
            out[t] = [dict(zip(cols, tuple(r))) for r in
                      conn.execute(f"SELECT {','.join(cols)} FROM {t} WHERE {key} IN ({','.join('?' * len(ids))})", ids)]
    return out


def _commit() -> str:
    try:
        r = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=Path(__file__).parent, capture_output=True, text=True, timeout=5)
        return r.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def take(conn: sqlite3.Connection, factor_ids: Iterable[str], reason: str, since: Optional[str] = None) -> Optional[str]:
    """留底 factor_ids 从 since 起的全部旧值。没有旧值返回 None;存不下来抛异常(调用方不要接住再继续算)。"""
    ids = list(dict.fromkeys(factor_ids))
    df = _rows(conn, ids, since, None)
    if df.empty:
        return None
    now, base = datetime.now(CN), root(conn)
    name = f"{now:%Y%m%d-%H%M%S}-{ids[0]}" + (f"等{len(ids)}个" if len(ids) > 1 else "")
    n = 2
    while (base / name).exists():
        name, n = f"{name.split('~')[0]}~{n}", n + 1
    tmp = base / f".{name}.tmp"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    try:
        df.to_parquet(tmp / "values.parquet", index=False, compression="zstd")
        pd.testing.assert_frame_equal(pd.read_parquet(tmp / "values.parquet"), df)
        meta = {"id": name, "reason": reason, "taken_at": now.isoformat(timespec="seconds"), "code": _commit(), "factor_ids": ids,
                "since": since or df["date"].min(), "until": df["date"].max(), "rows": len(df), "definitions": _definitions(conn, ids)}
        _dump(tmp / "meta.json", meta)
        os.replace(tmp, base / name)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    logger.info("[留底] %s:%s,%d 行(%s ~ %s)", name, reason, len(df), meta["since"], meta["until"])
    return name


def _dump(p: Path, obj: dict) -> None:
    t = p.with_name(p.name + ".new")
    t.write_text(json.dumps(obj, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    os.replace(t, p)


def load(conn, snap: str) -> tuple[dict, pd.DataFrame]:
    d = root(conn) / snap
    if snap.startswith(".") or "/" in snap or not (d / "meta.json").exists():
        raise FileNotFoundError(f"没有这份留底:{snap}")
    return json.loads((d / "meta.json").read_text(encoding="utf-8")), pd.read_parquet(d / "values.parquet")


def diff_stats(old: pd.Series, new: pd.Series) -> dict:
    """同一索引(日期在第一层)的新旧值 → 条数、相同比例、每天排名相关的中位数、要不要留意。"""
    old, new = old.dropna(), new.dropna()
    j = pd.concat([old.rename("a"), new.rename("b")], axis=1)
    both = j.dropna()
    day = both.index.get_level_values(0)
    rk = both.groupby(day).rank()
    n = rk.groupby(day).size()
    rk = rk[(n.reindex(day) >= 30).to_numpy()]
    d = rk.index.get_level_values(0)
    c = rk - rk.groupby(d).transform("mean")
    num, va, vb = ((x * y).groupby(d).sum() for x, y in ((c.a, c.b), (c.a, c.a), (c.b, c.b)))
    corr = (num / np.sqrt((va * vb).where(va * vb > 0))).dropna()
    lost = float(j["b"].isna().sum() / max(1, len(old)))
    rc = round(float(corr.median()), 4) if len(corr) else None
    return {"old": len(old), "new": len(new), "both": len(both), "only_old": int(j["b"].isna().sum()), "only_new": int(j["a"].isna().sum()),
            "same": round(float(((both.a - both.b).abs() <= SAME_TOL).mean()), 4) if len(both) else None,
            "rank_corr": rc, "worst_day": [str(corr.idxmin())[:10], round(float(corr.min()), 4)] if len(corr) else None,
            "days_low": int((corr < DAY_CORR_MIN).sum()),
            "flag": bool(lost > LOST_MAX or (rc is not None and rc < RANK_CORR_MIN) or (corr < DAY_CORR_MIN).any())}


def compare(conn: sqlite3.Connection, snap: Optional[str]) -> Optional[dict]:
    """现在的值和留底比,结果写回留底。snap 为 None(没有旧值)返回 None。"""
    if snap is None:
        return None
    meta, old = load(conn, snap)
    new = _rows(conn, meta["factor_ids"], meta["since"], meta["until"])
    key = ["date", "stock_id"]
    f = {i: diff_stats(old[old.factor_id == i].set_index(key)["value"], new[new.factor_id == i].set_index(key)["value"]) for i in meta["factor_ids"]}
    out = {"snapshot": snap, "compared_at": datetime.now(CN).isoformat(timespec="seconds"), "factors": f, "flagged": [i for i, x in f.items() if x["flag"]]}
    _dump(root(conn) / snap / "meta.json", {**meta, "after": out})
    if out["flagged"]:
        logger.warning("[留底] %s:新旧差得多 %s", snap, out["flagged"])
    return out


def restore(conn: sqlite3.Connection, snap: str, apply: bool = False, days_per_commit: int = 20) -> dict:
    """退回留底时的值和定义。默认只预览。退回前把现在的值也留一份,所以退回本身也能撤销。
    只动留底覆盖的日期;之后每日任务写的新日子不动。中途断了重跑一遍即可。"""
    from services.factor_values_wide import FACTOR_ID_TO_COL

    meta, old = load(conn, snap)
    ids, lo, hi = meta["factor_ids"], meta["since"], meta["until"]
    ph = ",".join("?" * len(ids))
    count = lambda cond, *a: conn.execute(f"SELECT COUNT(*) FROM factor_values WHERE factor_id IN ({ph}) AND {cond}", (*ids, *a)).fetchone()[0]  # noqa: E731
    out = {"snapshot": snap, "factor_ids": ids, "since": lo, "until": hi, "rows_to_restore": len(old),
           "rows_now": count("date BETWEEN ? AND ?", lo, hi), "later_rows_untouched": count("date > ?", hi), "applied": False}
    if not apply:
        return out
    out["undo_snapshot"] = take(conn, ids, f"退回 {snap} 之前", since=lo)
    days = sorted({r[0] for r in conn.execute(f"SELECT DISTINCT date FROM factor_values WHERE factor_id IN ({ph}) AND date BETWEEN ? AND ?", (*ids, lo, hi))}
                  | set(old["date"]))
    wide = {i: FACTOR_ID_TO_COL[i] for i in ids if i in FACTOR_ID_TO_COL and _has(conn, "factor_values_wide")}
    by_day = dict(tuple(old.groupby("date")))
    for k, d in enumerate(days, 1):
        conn.execute(f"DELETE FROM factor_values WHERE factor_id IN ({ph}) AND date=?", (*ids, d))
        for c in wide.values():
            conn.execute(f"UPDATE factor_values_wide SET {c}=NULL WHERE calc_date=?", (d,))
        g = by_day.get(d)
        if g is not None:
            rows = [(int(s), d, i, None if v != v else v, None if r != r else int(r)) for s, i, v, r in zip(g.stock_id, g.factor_id, g.value, g["rank"])]
            conn.executemany("INSERT INTO factor_values (stock_id, date, factor_id, value, rank) VALUES (?,?,?,?,?)", rows)
            for i, c in wide.items():
                conn.executemany(f"UPDATE factor_values_wide SET {c}=? WHERE stock_id=? AND calc_date=?", [(v, s, d) for s, _, f, v, _ in rows if f == i])
        if k % days_per_commit == 0:
            conn.commit()
    for t, rows in meta["definitions"].items():
        key = DEFS[t]
        for r in rows:
            cols = [c for c in r if c not in ("id", key)]
            conn.execute(f"UPDATE {t} SET {','.join(f'{c}=?' for c in cols)} WHERE {key}=?", (*[r[c] for c in cols], r[key]))
    conn.commit()
    x = compare(conn, snap)
    out["applied"] = True
    out["matches_snapshot"] = all(f["only_old"] == f["only_new"] == 0 and f["same"] in (1.0, None) for f in x["factors"].values())
    return out


def listing(conn) -> list[dict]:
    base, out = root(conn), []
    for p in sorted(base.glob("*/meta.json")) if base.exists() else []:
        m = json.loads(p.read_text(encoding="utf-8"))
        out.append({k: m.get(k) for k in ("id", "reason", "taken_at", "code", "factor_ids", "since", "until", "rows")}
                   | {"flagged": (m.get("after") or {}).get("flagged"), "mb": round(sum(f.stat().st_size for f in p.parent.iterdir()) / 2**20, 1)})
    return out


def prune(conn, older_than_days: int, apply: bool = False) -> list[str]:
    """删掉早于 N 天的留底。默认只列出。"""
    cut = (datetime.now(CN) - timedelta(days=older_than_days)).isoformat()
    old = [m["id"] for m in listing(conn) if m["taken_at"] < cut]
    if apply:
        for i in old:
            shutil.rmtree(root(conn) / i)
    return old


# ── ArcticDB:整表重写的 symbol ──

def take_symbol(lib, symbol: str) -> Optional[str]:
    """钉住 symbol 现在的版本(整表重写、清理旧版本都不会丢)。还没有这张表返回 None。"""
    if not lib.has_symbol(symbol):
        return None
    now, have = datetime.now(CN), lib.list_snapshots()
    while (name := f"{ARCTIC_PREFIX}{symbol}_{now:%Y%m%d_%H%M%S}") in have:      # 同一秒打两次:名字顺延一秒
        now += timedelta(seconds=1)
    lib.snapshot(name, metadata={"code": _commit(), "symbol": symbol}, versions={symbol: int(lib.read_metadata(symbol).version)})
    logger.info("[留底] ArcticDB 快照 %s", name)
    return name


def _years(lib, symbol: str, as_of=None) -> list[tuple[pd.Timestamp, pd.Timestamp]]:
    a, b = lib.get_description(symbol, as_of=as_of).date_range
    return [(pd.Timestamp(y, 1, 1), pd.Timestamp(y, 12, 31, 23, 59, 59)) for y in range(pd.Timestamp(a).year, pd.Timestamp(b).year + 1)]


def compare_symbol(lib, symbol: str, snap: str) -> dict:
    """逐年、逐列对比(只比两边都有的列和留底覆盖的日期)。"""
    end = pd.Timestamp(lib.get_description(symbol, as_of=snap).date_range[1])
    parts: dict[str, list] = {}
    for lo, hi in _years(lib, symbol, snap):
        o = lib.read(symbol, as_of=snap, date_range=(lo, min(hi, end))).data
        n = lib.read(symbol, date_range=(lo, min(hi, end))).data
        for c in o.columns.intersection(n.columns):
            parts.setdefault(c, []).append(diff_stats(o[c], n[c]))
    f = {}
    for c, p in parts.items():
        tot = {k: sum(x[k] for x in p) for k in ("old", "new", "both", "only_old", "only_new", "days_low")}
        rc = [x["rank_corr"] for x in p if x["rank_corr"] is not None]
        f[c] = {**tot, "same": round(sum((x["same"] or 0) * x["both"] for x in p) / max(1, tot["both"]), 4),
                "rank_corr_worst_year": min(rc) if rc else None,
                "flag": bool(tot["only_old"] > LOST_MAX * max(1, tot["old"]) or (rc and min(rc) < RANK_CORR_MIN) or tot["days_low"])}
    return {"snapshot": snap, "symbol": symbol, "factors": f, "flagged": [c for c, x in f.items() if x["flag"]]}


def restore_symbol(lib, symbol: str, snap: str, uri=None, apply: bool = False) -> dict:
    """把 symbol 写回快照里的版本(先把现在的也钉住)。之后几天的值由每日任务自动补上。"""
    from services import arctic_store as st

    d = lib.get_description(symbol, as_of=snap)
    out = {"snapshot": snap, "symbol": symbol, "rows_to_restore": int(d.row_count), "rows_now": int(lib.get_description(symbol).row_count), "applied": False}
    if not apply:
        return out
    meta = lib.read_metadata(symbol, as_of=snap).metadata
    with st.writer_lock(symbol, uri=uri):
        out["undo_snapshot"] = take_symbol(lib, symbol)
        first = True
        for lo, hi in _years(lib, symbol, snap):
            df = lib.read(symbol, as_of=snap, date_range=(lo, hi)).data
            if len(df):
                (lib.write if first else lib.append)(symbol, df, metadata=meta, prune_previous_versions=True)
                first = False
    out["applied"] = True
    out["rows_after"] = int(lib.get_description(symbol).row_count)
    return out
