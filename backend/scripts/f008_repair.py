#!/usr/bin/env python3
"""F008 / 评分表估值分(val_score)里被"基本面评分的估值单项"顶替的日子,换回估值引擎的分。默认只预览。

原因:services/score_history_expand.py 以前在当天 F008 还没写时,用 factor_scores.value_score 前填,再把它写进
comprehensive_scores.val_score。那几天全市场的估值分都成了另一个口径(多数是默认 50)。估值引擎自己的分
(valuation_scores)每天都在,所以能准确补回。
坏日子:F008 ≥ 200 只,且 ≥ 90% 等于当时最新的 factor_scores.value_score。
替换:各股取 valuation_scores 里 ≤ 当天的最新一行;没有的置空(评分表)/ 删掉(F008)。写库前备份,一个事务。

    cd backend && ../venv-quant/bin/python scripts/f008_repair.py                      # 只预览
    cd backend && ../venv-quant/bin/python scripts/f008_repair.py --apply 20261217     # 备份后写库
    cd backend && ../venv-quant/bin/python scripts/f008_repair.py --restore 20261217
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from db_util import connect_db  # noqa: E402

MIN_N, MIN_SHARE = 200, 0.9


def _asof(conn, table: str, col: str, date_col: str, day: str) -> dict[int, tuple[float, str]]:
    """{stock_id: (值, 来源日)}:每只股票 ≤ day 的最新一行(值为空的股票不在里面)。"""
    rows = conn.execute(
        f"""SELECT t.stock_id, t.{col}, t.{date_col} FROM {table} t
            JOIN (SELECT stock_id, MAX({date_col}) md FROM {table} WHERE {date_col} <= ? GROUP BY stock_id) m
              ON m.stock_id = t.stock_id AND m.md = t.{date_col}""", (day,)).fetchall()
    return {int(r[0]): (float(r[1]), str(r[2])[:10]) for r in rows if r[1] is not None}


def _f008(conn, day: str) -> dict[int, float]:
    return {int(r[0]): float(r[1]) for r in conn.execute(
        "SELECT stock_id, value FROM factor_values WHERE factor_id='F008' AND date=? AND value IS NOT NULL", (day,))}


def scan(conn) -> list[dict]:
    """逐天判断,返回坏日子:n、等于估值单项的占比、正好 50 的只数、估值引擎有分的只数、来源最早日。"""
    out = []
    days = [r[0] for r in conn.execute(
        "SELECT date FROM factor_values WHERE factor_id='F008' GROUP BY date HAVING COUNT(*) >= ? ORDER BY date", (MIN_N,))]
    for d in days:
        cur = _f008(conn, d)
        fs = _asof(conn, "factor_scores", "value_score", "calc_date", d)
        hit = sum(1 for s, v in cur.items() if s in fs and abs(fs[s][0] - v) < 0.011)
        if not cur or hit < MIN_SHARE * len(cur):
            continue
        val = _asof(conn, "valuation_scores", "composite_score", "date", d)
        src = [val[s][1] for s in cur if s in val]
        out.append({"date": d, "n": len(cur), "share": round(hit / len(cur), 3),
                    "at_50": sum(1 for v in cur.values() if abs(v - 50) < 0.01),
                    "with_source": len(src), "oldest_source": min(src) if src else None})
    return out


def _exists(conn, name: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def _names(tag: str) -> tuple[str, str, str]:
    if not re.fullmatch(r"\d{8}[a-z]?", tag or ""):
        raise SystemExit(f"TAG 要像 20261217(或 20261217b),收到 {tag!r}")
    return f"f008_repair_val_bak_{tag}", f"f008_repair_fv_bak_{tag}", f"f008_repair_wide_bak_{tag}"


def apply(conn, tag: str) -> dict:
    names = _names(tag)
    if any(_exists(conn, n) for n in names):
        raise SystemExit(f"备份表 {names} 已存在,未写库,停下")
    bad = [b["date"] for b in scan(conn)]
    if not bad:
        return {"bad_days": 0, "note": "没有坏日子,未写库"}
    bval, bfv, bwide = names
    res = {"bad_days": len(bad), "first": bad[0], "last": bad[-1], "val_updated": 0, "f008_written": 0, "no_source": 0}
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(f"CREATE TABLE {bval} (stock_id INTEGER, calc_date TEXT, val_score REAL)")
        conn.execute(f"CREATE TABLE {bfv} AS SELECT * FROM factor_values WHERE 0")
        conn.execute(f"CREATE TABLE {bwide} (stock_id INTEGER, calc_date TEXT, f008 REAL)")
        for d in bad:
            conn.execute(f"INSERT INTO {bval} SELECT stock_id, calc_date, val_score FROM comprehensive_scores WHERE calc_date=?", (d,))
            conn.execute(f"INSERT INTO {bfv} SELECT * FROM factor_values WHERE factor_id='F008' AND date=?", (d,))
            conn.execute(f"INSERT INTO {bwide} SELECT stock_id, calc_date, f008 FROM factor_values_wide WHERE calc_date=?", (d,))
            val = _asof(conn, "valuation_scores", "composite_score", "date", d)
            cur = _f008(conn, d)
            sids = {r[0] for r in conn.execute("SELECT stock_id FROM comprehensive_scores WHERE calc_date=?", (d,))}
            res["no_source"] += sum(1 for s in cur if s not in val)
            res["val_updated"] += conn.executemany(
                "UPDATE comprehensive_scores SET val_score=? WHERE stock_id=? AND calc_date=?",
                [(val[s][0] if s in val else None, s, d) for s in sids]).rowcount
            conn.execute("DELETE FROM factor_values WHERE factor_id='F008' AND date=?", (d,))
            rows = [(s, d, round(val[s][0], 2)) for s in cur if s in val]
            conn.executemany("INSERT INTO factor_values (stock_id, date, factor_id, value) VALUES (?,?,'F008',?)", rows)
            conn.execute("UPDATE factor_values_wide SET f008=NULL WHERE calc_date=?", (d,))
            conn.executemany("UPDATE factor_values_wide SET f008=? WHERE stock_id=? AND calc_date=?",
                             [(v, s, dd) for s, dd, v in rows])
            res["f008_written"] += len(rows)
        conn.commit()
    except BaseException:
        if conn.in_transaction:
            conn.rollback()
        raise
    res["bad_days_after"] = len(scan(conn))
    res["backup"] = list(names)
    return res


def restore(conn, tag: str) -> dict:
    bval, bfv, bwide = _names(tag)
    if not all(_exists(conn, n) for n in (bval, bfv, bwide)):
        raise SystemExit(f"找不到备份表 {bval} / {bfv} / {bwide}")
    try:
        conn.execute("BEGIN IMMEDIATE")
        days = [r[0] for r in conn.execute(f"SELECT DISTINCT date FROM {bfv}").fetchall()]
        v = conn.executemany("UPDATE comprehensive_scores SET val_score=? WHERE stock_id=? AND calc_date=?",
                             conn.execute(f"SELECT val_score, stock_id, calc_date FROM {bval}").fetchall()).rowcount
        for d in days:
            conn.execute("DELETE FROM factor_values WHERE factor_id='F008' AND date=?", (d,))
        f = conn.execute(f"INSERT INTO factor_values SELECT * FROM {bfv}").rowcount
        w = conn.executemany("UPDATE factor_values_wide SET f008=? WHERE stock_id=? AND calc_date=?",
                             conn.execute(f"SELECT f008, stock_id, calc_date FROM {bwide}").fetchall()).rowcount
        conn.commit()
    except BaseException:
        if conn.in_transaction:
            conn.rollback()
        raise
    return {"days": len(days), "val_restored": v, "f008_restored": f, "wide_restored": w}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--apply", metavar="TAG")
    g.add_argument("--restore", metavar="TAG")
    a = ap.parse_args()
    conn = connect_db(write=True) if (a.apply or a.restore) else connect_db(ro=True)
    try:
        if a.apply:
            r = apply(conn, a.apply)
        elif a.restore:
            r = restore(conn, a.restore)
        else:
            bad = scan(conn)
            for b in bad:
                print(b)
            r = {"bad_days": len(bad), "note": "预览:未写库(加 --apply TAG 才写)"}
    finally:
        conn.close()
    for k, v in r.items():
        print(f"{k}: {v}")


if __name__ == "__main__":
    main()
