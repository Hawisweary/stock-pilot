#!/usr/bin/env python3
"""评分表 comprehensive_scores 索引整理(P13 性能第 5 条,默认只预览)。

    cd backend && python scripts/score_index_tune.py                    # 预览:现有索引、哪些重复、要加的覆盖索引、查询计时
    cd backend && python scripts/score_index_tune.py --apply            # 记下被删索引的建表语句后:加覆盖索引、删重复索引
    cd backend && python scripts/score_index_tune.py --restore 20261218 # 按记录恢复被删索引、删掉新加的覆盖索引

为什么:
- 回测 / IC 读一个分数(composite_v5)要按日期范围扫整张宽表,每行带 v5_breakdown_json 等大字段(开发机读 4.3 秒,
  只读索引列约 0.1 秒)。加覆盖索引 (calc_date, stock_id, composite_v5),这类查询只读索引不碰表
- (stock_id, calc_date) 上除了建表 UNIQUE 自带的唯一索引,还有几条列完全相同的普通索引(开发机 4 条,
  ASC / DESC 都有;SQLite 能反向走唯一索引,DESC 版本也多余)。每条都要随每次写评分更新,删掉

"重复"的认定:非唯一、非部分索引,列和顺序与 UNIQUE(stock_id, calc_date) 的自动索引完全相同(不看 ASC / DESC)。
建 / 删索引要拿写锁,主库上建覆盖索引要几秒到几十秒:在夜间任务、导入都没在跑时执行。
被删索引的建表语句先写到 data/backups/score_index_tune_<北京日期>.json(已存在就拒绝),--restore 按它恢复。
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import config  # noqa: E402

TABLE = "comprehensive_scores"
COVER_NAME = "idx_cs_date_stock_v5"
COVER_SQL = f"CREATE INDEX IF NOT EXISTS {COVER_NAME} ON {TABLE}(calc_date, stock_id, composite_v5)"
KEY = ["stock_id", "calc_date"]
SAMPLE_SQL = f"""SELECT cs.stock_id, cs.calc_date, cs.composite_v5 FROM {TABLE} cs
                 WHERE cs.composite_v5 IS NOT NULL AND cs.calc_date BETWEEN ? AND ?"""


def _tag() -> str:
    return datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y%m%d")


def _backup_path(tag: str) -> Path:
    return Path(config.DATA_DIR) / "backups" / f"score_index_tune_{tag}.json"


def indexes(conn: sqlite3.Connection) -> list[dict]:
    out = []
    for _seq, name, unique, origin, partial in conn.execute(f"PRAGMA index_list('{TABLE}')"):
        cols = [r[2] for r in conn.execute(f"PRAGMA index_info('{name}')")]
        sql = conn.execute("SELECT sql FROM sqlite_master WHERE type='index' AND name=?", (name,)).fetchone()
        out.append({"name": name, "unique": bool(unique), "origin": origin, "partial": bool(partial),
                    "cols": cols, "sql": sql[0] if sql else None})
    return out


def plan(conn: sqlite3.Connection) -> dict:
    idx = indexes(conn)
    has_unique_key = any(i["unique"] and i["cols"] == KEY for i in idx)
    dup = [i for i in idx if has_unique_key and not i["unique"] and not i["partial"]
           and i["cols"] == KEY and i["sql"]]
    return {
        "indexes": [{k: i[k] for k in ("name", "unique", "cols")} for i in idx],
        "unique_key_index": has_unique_key,
        "drop": [i["name"] for i in dup],
        "drop_sql": {i["name"]: i["sql"] for i in dup},
        "add": None if any(i["name"] == COVER_NAME for i in idx) else COVER_SQL,
    }


def time_sample(conn: sqlite3.Connection, days: int = 120) -> dict:
    last = conn.execute(f"SELECT MAX(calc_date) FROM {TABLE}").fetchone()[0]
    if not last:
        return {"rows": 0}
    dates = [r[0] for r in conn.execute(
        f"SELECT DISTINCT calc_date FROM {TABLE} WHERE calc_date<=? ORDER BY calc_date DESC LIMIT ?", (last, days))]
    lo, hi = dates[-1], dates[0]
    qp = [r[-1] for r in conn.execute("EXPLAIN QUERY PLAN " + SAMPLE_SQL, (lo, hi))]
    t0 = time.perf_counter()
    n = len(conn.execute(SAMPLE_SQL, (lo, hi)).fetchall())
    return {"range": f"{lo}~{hi}", "rows": n, "seconds": round(time.perf_counter() - t0, 2), "plan": qp}


def apply(conn: sqlite3.Connection, p: dict, tag: str) -> dict:
    bp = _backup_path(tag)
    if bp.exists():
        raise SystemExit(f"记录 {bp} 已存在,拒绝覆盖(换 --tag)")
    bp.parent.mkdir(parents=True, exist_ok=True)
    bp.write_text(json.dumps({"dropped": p["drop_sql"], "added": COVER_NAME if p["add"] else None},
                             ensure_ascii=False, indent=1), encoding="utf-8")
    t0 = time.perf_counter()
    with conn:
        if p["add"]:
            conn.execute(p["add"])
        for name in p["drop"]:
            conn.execute(f'DROP INDEX IF EXISTS "{name}"')
    return {"记录": str(bp), "加": COVER_NAME if p["add"] else None, "删": p["drop"],
            "秒": round(time.perf_counter() - t0, 1)}


def restore(conn: sqlite3.Connection, tag: str) -> dict:
    bp = _backup_path(tag)
    rec = json.loads(bp.read_text(encoding="utf-8"))
    with conn:
        for _name, sql in rec["dropped"].items():
            conn.execute(sql.replace("CREATE INDEX ", "CREATE INDEX IF NOT EXISTS ", 1)
                         if "IF NOT EXISTS" not in sql else sql)
        if rec.get("added"):
            conn.execute(f'DROP INDEX IF EXISTS "{rec["added"]}"')
    return {"恢复": list(rec["dropped"]), "删掉新加": rec.get("added")}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--db", default=None, help="默认 config.DB_PATH")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--restore", default=None, metavar="TAG")
    ap.add_argument("--tag", default=None, help="记录文件日期标签,默认北京今天")
    ap.add_argument("--no-timing", action="store_true")
    a = ap.parse_args(argv)
    db = a.db or config.DB_PATH

    if a.restore:
        conn = sqlite3.connect(db, timeout=60)
        try:
            print(json.dumps(restore(conn, a.restore), ensure_ascii=False))
        finally:
            conn.close()
        return 0

    uri = f"file:{db}?mode=ro" if not a.apply else db
    conn = sqlite3.connect(uri, uri=not a.apply, timeout=60)
    try:
        p = plan(conn)
        out = {k: p[k] for k in ("indexes", "unique_key_index", "drop", "add")}
        if not a.no_timing:
            out["计时(改前)"] = time_sample(conn)
        if not p["unique_key_index"]:
            out["停止"] = "没有 UNIQUE(stock_id, calc_date) 唯一索引,不认定重复,未改"
            print(json.dumps(out, ensure_ascii=False, indent=1))
            return 2
        if a.apply:
            out["执行"] = apply(conn, p, a.tag or _tag())
            if not a.no_timing:
                out["计时(改后)"] = time_sample(conn)
        print(json.dumps(out, ensure_ascii=False, indent=1))
        if not a.apply:
            print("预览:未改库")
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
