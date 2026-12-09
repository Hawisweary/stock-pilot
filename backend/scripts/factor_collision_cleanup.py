#!/usr/bin/env python3
"""清理因子合成撞号留下的数据(默认只预览,加 --apply 才写库)。

背景:因子合成预设以前把合成因子编号分成了 F016–F024、F031 等,和内置技术因子撞号;
每次合成都把 SQLite factor_values 里同编号、当天的技术因子值覆盖掉。代码已改(派生因子从 F900 起,
见 services/factor_ids.py),这里清理已经留下的:

1. 找被覆盖的日子:登记表里撞号的合成因子都存了方法和权重(formula JSON)。按它用同一天
   SQLite 里的 F010–F013 重算合成值(保留 2 位小数,和当时写入一致),某天 ≥ 90% 的股票
   和库里的值一模一样,就是被覆盖的那天。不依赖新回算的数据,也不靠相关系数猜。
2. 被覆盖的日子:用 ArcticDB factor_tech 当天的新值替换(保留 2 位小数);F023 / F031 在
   factor_tech 里定义已改(v2),没有旧定义的正确值,直接删掉那几天。
3. 登记表里撞号的行改回内置因子的名字 / 类别 / 公式。
4. 合成预设的重复登记:以前 IC_IR / 滚动最优每跑一次都新登记一个编号(F032–F899 里一大串同名的
   tech_multi_ic_ir / tech_multi_rolling,每个只有一天的值),代码已改成按名字沿用 F900+ 的编号
   (services/factor_ids.merge_output_id)。这些重复的登记行和它们的值一起删掉(只认三个预设名,
   "因子组合"等别的派生因子不动)。

写库前把要动的行备份到 factor_values_collision_bak_<日期>、整张登记表备份到
factor_registry_bak_<日期>(备份表已存在就拒绝);写入在一个短事务里完成。

用法:
  cd backend && python scripts/factor_collision_cleanup.py            # 只预览
  cd backend && python scripts/factor_collision_cleanup.py --apply    # 备份后写库
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import config  # noqa: E402
from services.factor_factory import BUILTIN_FACTORS  # noqa: E402

FACTOR_TECH = "factor_tech"
DEF_CHANGED = {"F023", "F031"}  # factor_tech 里定义已改(v2),被覆盖的日子只删不补
MERGE_CATEGORIES = ("合成",)
MATCH_TOL = 0.0051
MATCH_FRAC = 0.9
MIN_STOCKS = 20  # 5/31 那种非交易日只有合成写的几十行,也要认出来;20 只全部对到分不可能是巧合

BUILTIN = {fid: (name, cat, formula) for fid, name, cat, formula in BUILTIN_FACTORS}
PRESET_NAMES = ("tech_multi_equal", "tech_multi_ic_ir", "tech_multi_rolling")  # factor_merge_preset.PRESETS
DUP_RANGE = (32, 899)  # 内置段之后、F900 之前:旧分配法留下的重复登记


def duplicate_merges(conn) -> list[str]:
    """合成预设名下、编号落在 F032–F899 的登记行(不含撞内置编号的那些,那些另行改回)。"""
    ph = ",".join("?" * len(PRESET_NAMES))
    out = []
    for (fid,) in conn.execute(
        f"SELECT factor_id FROM factor_registry WHERE category='合成' AND name IN ({ph})", PRESET_NAMES
    ).fetchall():
        if fid in BUILTIN or not (fid or "").startswith("F") or not fid[1:].isdigit():
            continue
        if DUP_RANGE[0] <= int(fid[1:]) <= DUP_RANGE[1]:
            out.append(fid)
    return sorted(out, key=lambda f: int(f[1:]))


def _count_values(conn, fids: list[str]) -> int:
    n = 0
    for i in range(0, len(fids), 500):
        chunk = fids[i:i + 500]
        n += conn.execute(f"SELECT COUNT(*) FROM factor_values WHERE factor_id IN ({','.join('?' * len(chunk))})",
                          chunk).fetchone()[0]
    return n


def colliding_merges(conn) -> list[dict]:
    """登记表里落在内置编号上的合成因子 → [{factor_id, name, method, weights}]。"""
    out = []
    ph = ",".join("?" * len(MERGE_CATEGORIES))
    for fid, name, cat, formula in conn.execute(
        f"SELECT factor_id, name, category, formula FROM factor_registry WHERE category IN ({ph}) ORDER BY factor_id",
        MERGE_CATEGORIES,
    ).fetchall():
        if fid not in BUILTIN:
            continue
        try:
            meta = json.loads(formula or "{}")
        except (TypeError, ValueError):
            meta = {}
        inputs = meta.get("inputs") or []
        weights = meta.get("weights") or ({f: 1.0 for f in inputs} if meta.get("method") == "equal" else None)
        out.append({"factor_id": fid, "name": name, "method": meta.get("method"), "weights": weights})
    return out


def expected_merge(inputs: dict[str, pd.DataFrame], weights: dict[str, float]) -> pd.DataFrame:
    """inputs: 因子 → (date × stock_id) 宽表。按合成当时的算法:有值的输入加权平均,再保留 2 位。"""
    num = None
    den = None
    for f, w in weights.items():
        x = inputs.get(f)
        if x is None:
            continue
        num = x.fillna(0) * w if num is None else num.add(x.fillna(0) * w, fill_value=0)
        m = x.notna().astype(float) * w
        den = m if den is None else den.add(m, fill_value=0)
    if num is None:
        return pd.DataFrame()
    return (num / den.where(den > 0)).round(2)


def overwritten_dates(stored: pd.DataFrame, expected: pd.DataFrame) -> list[str]:
    """stored / expected: (date × stock_id)。某天 ≥ MATCH_FRAC 的股票值一模一样 → 被覆盖。"""
    s, e = stored.align(expected, join="inner")
    both = s.notna() & e.notna()
    hit = ((s - e).abs() <= MATCH_TOL) & both
    n = both.sum(axis=1)
    frac = hit.sum(axis=1) / n.where(n > 0)
    return sorted(str(d) for d in frac[(n >= MIN_STOCKS) & (frac >= MATCH_FRAC)].index)


def _wide(conn, fid: str) -> pd.DataFrame:
    df = pd.read_sql("SELECT date, stock_id, value FROM factor_values WHERE factor_id=?", conn, params=[fid])
    if df.empty:
        return pd.DataFrame()
    return df.pivot_table(index="date", columns="stock_id", values="value", aggfunc="last")


def plan(conn) -> dict:
    merges = colliding_merges(conn)
    cache: dict[str, pd.DataFrame] = {}

    def wide(f):
        if f not in cache:
            cache[f] = _wide(conn, f)
        return cache[f]

    items = []
    for m in merges:
        fid = m["factor_id"]
        item = {"factor_id": fid, "merge_name": m["name"], "method": m["method"],
                "action": "delete" if fid in DEF_CHANGED else "replace", "dates": []}
        if m["weights"]:
            exp = expected_merge({f: wide(f) for f in m["weights"]}, m["weights"])
            if not exp.empty:
                item["dates"] = overwritten_dates(wide(fid), exp)
        else:
            item["note"] = "登记里没有方法 / 权重,只改登记、不动值"
        items.append(item)
    dups = duplicate_merges(conn)
    return {"items": items, "registry_fix": [m["factor_id"] for m in merges],
            "duplicates": dups, "duplicate_values": _count_values(conn, dups)}


def replacement_rows(fid: str, dates: list[str], code_to_sid: dict[str, int], lib=None) -> list[tuple]:
    """factor_tech 里这几天该因子的新值 → [(stock_id, date, factor_id, value)]。"""
    from services import arctic_store as st

    if not dates:
        return []
    lib = lib or st.get_library(st.LIB_CN, create=False)
    df = lib.read(FACTOR_TECH, date_range=(pd.Timestamp(min(dates)), pd.Timestamp(max(dates))),
                  columns=[fid]).data
    df = df[fid].dropna().reset_index()
    df["d"] = df["trade_date"].dt.strftime("%Y-%m-%d")
    df = df[df["d"].isin(set(dates))]
    df["sid"] = df["ts_code"].str[:6].map(code_to_sid)
    df = df[df["sid"].notna()]
    return [(int(r.sid), r.d, fid, round(float(getattr(r, fid)), 2)) for r in df.itertuples(index=False)]


def apply(db_path: str, p: dict, *, tag: str | None = None, lib=None) -> dict:
    tag = tag or date.today().strftime("%Y%m%d")
    bak_vals, bak_reg = f"factor_values_collision_bak_{tag}", f"factor_registry_bak_{tag}"
    conn = sqlite3.connect(db_path, timeout=60)
    try:
        conn.execute("PRAGMA busy_timeout=60000")
        for t in (bak_vals, bak_reg):
            if conn.execute("SELECT 1 FROM sqlite_master WHERE name=?", (t,)).fetchone():
                raise SystemExit(f"备份表 {t} 已存在,未写库,停下")
        code_to_sid = {str(c): int(i) for i, c in conn.execute("SELECT id, code FROM stocks").fetchall() if c}
        # 替换值先在事务外读好(ArcticDB),写库事务只做 SQLite
        repl = {it["factor_id"]: replacement_rows(it["factor_id"], it["dates"], code_to_sid, lib)
                for it in p["items"] if it["action"] == "replace" and it["dates"]}
        res = {"backup_values": bak_vals, "backup_registry": bak_reg, "factors": {}}
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(f"CREATE TABLE {bak_reg} AS SELECT * FROM factor_registry")
        conn.execute(f"CREATE TABLE {bak_vals} AS SELECT * FROM factor_values WHERE 0")
        for it in p["items"]:
            fid = it["factor_id"]
            deleted = inserted = 0
            for d in it["dates"]:
                conn.execute(f"INSERT INTO {bak_vals} SELECT * FROM factor_values WHERE factor_id=? AND date=?",
                             (fid, d))
                deleted += conn.execute("DELETE FROM factor_values WHERE factor_id=? AND date=?",
                                        (fid, d)).rowcount
            rows = repl.get(fid, [])
            if rows:
                conn.executemany(
                    "INSERT INTO factor_values (stock_id, date, factor_id, value) VALUES (?,?,?,?)", rows)
                inserted = len(rows)
            res["factors"][fid] = {"dates": len(it["dates"]), "deleted": deleted, "inserted": inserted}
        for fid in p["registry_fix"]:
            name, cat, formula = BUILTIN[fid]
            conn.execute("UPDATE factor_registry SET name=?, category=?, formula=? WHERE factor_id=?",
                         (name, cat, formula, fid))
        res["registry_fixed"] = len(p["registry_fix"])
        dups = p.get("duplicates") or []
        dup_vals = 0
        for i in range(0, len(dups), 500):
            chunk = dups[i:i + 500]
            ph = ",".join("?" * len(chunk))
            conn.execute(f"INSERT INTO {bak_vals} SELECT * FROM factor_values WHERE factor_id IN ({ph})", chunk)
            dup_vals += conn.execute(f"DELETE FROM factor_values WHERE factor_id IN ({ph})", chunk).rowcount
            conn.execute(f"DELETE FROM factor_registry WHERE factor_id IN ({ph}) AND category='合成'", chunk)
        res["duplicates_removed"] = {"registry": len(dups), "values": dup_vals}
        res["backup_rows"] = conn.execute(f"SELECT COUNT(*) FROM {bak_vals}").fetchone()[0]
        conn.commit()
        return res
    except BaseException:
        if conn.in_transaction:
            conn.rollback()
        raise
    finally:
        conn.close()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--db", default=config.DB_PATH)
    ap.add_argument("--apply", action="store_true", help="备份后写库(不加只预览)")
    args = ap.parse_args(argv)

    conn = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True, timeout=30)
    try:
        p = plan(conn)
    finally:
        conn.close()
    for it in p["items"]:
        d = it["dates"]
        print(json.dumps({"factor_id": it["factor_id"], "merge": it["merge_name"], "method": it["method"],
                          "action": it["action"], "dates": len(d), "first": d[0] if d else None,
                          "last": d[-1] if d else None, **({"note": it["note"]} if it.get("note") else {})},
                         ensure_ascii=False))
    print(json.dumps({"登记要改回内置": p["registry_fix"],
                      "被覆盖的日子合计": sum(len(it["dates"]) for it in p["items"])}, ensure_ascii=False))
    d = p["duplicates"]
    print(json.dumps({"重复登记要删": len(d), "编号范围": [d[0], d[-1]] if d else None,
                      "这些编号的值行数": p["duplicate_values"]}, ensure_ascii=False))
    if not args.apply:
        print("预览:未写库(加 --apply 才写)")
        return 0
    print(json.dumps(apply(args.db, p), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
