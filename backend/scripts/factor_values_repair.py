#!/usr/bin/env python3
"""SQLite 技术因子值对照 ArcticDB factor_tech 逐天体检,坏的日子换成 factor_tech 的值(默认只预览)。

    cd backend && python scripts/factor_values_repair.py                        # 预览:最近 400 天全部技术因子
    cd backend && python scripts/factor_values_repair.py --factors F011,F024 --start 2026-09-01
    cd backend && python scripts/factor_values_repair.py --merge-check F016:2026-12-08   # 只读诊断:那天是不是合成写的
    cd backend && python scripts/factor_values_repair.py --apply bad            # 备份后替换预览里标出的坏日子
    cd backend && python scripts/factor_values_repair.py --apply F016:2026-12-08,F024:2026-10-15
    cd backend && python scripts/factor_values_repair.py --restore 20261211     # 按备份表原样恢复

为什么要有它(12/9 主机 factor_compare_bydate):
- F016 2026-12-08 一天和 factor_tech 截面相关很低,但撞号清理脚本的精确识别(≥90% 股票等于合成值)没认出来
- F024(5 日量价相关)10-13 ~ 10-21 五天对不上:SQLite 行情直到 10-13 约八成股票成交量按"手"记,10-14 起全部按"股"
  (个别股票更早换过,如 300476 7-30),窗口跨过换单位那天的成交量类因子(F011 / F024 / F025 / F027 / F028)都会乱

坏日子:某因子某天 SQLite 和 factor_tech 共有 ≥ --min-n 只股票、截面 Spearman 相关 < --bad(默认 0.5,同
factor_compare_bydate)。F023 / F031 在 factor_tech 里定义已改(v2),全部日子都对不上,不参与;F029 / F030 不在 factor_tech。
替换:先把要动的 factor_values 行(和宽表 factor_values_wide 里 F001–F015 对应行)备份到
factor_values_repair_bak_<北京日期> / factor_values_wide_repair_bak_<北京日期>(已存在就拒绝),删掉那天该因子的值,
写入 factor_tech 当天的值(2 位小数,和每日写入同口径);factor_tech 没有值的股票那天就没有值。一个短事务。
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import config  # noqa: E402

DEF_CHANGED = {"F023", "F031"}
WIDE = {f"F{i:03d}": f"f{i:03d}" for i in range(1, 16)}
BAK_VALUES, BAK_WIDE = "factor_values_repair_bak_{}", "factor_values_wide_repair_bak_{}"


def default_factors() -> list[str]:
    from services import factor_panel as fp

    return [f for f in fp.FACTOR_IDS if f not in DEF_CHANGED]


def arctic_loader(start: str, end: str, factors: list[str], lib=None) -> pd.DataFrame:
    """factor_tech 区间 → 表:索引 (日期 YYYY-MM-DD, 6 位代码),列 = 因子(已按 2 位小数)。"""
    from services import arctic_store as st
    from services.factor_tech import FACTOR_TECH

    lib = lib or st.get_library(st.LIB_CN, create=False)
    df = st.read_panel(FACTOR_TECH, pd.Timestamp(start), pd.Timestamp(end), columns=factors, lib=lib)
    if df is None or df.empty:
        return pd.DataFrame(columns=factors)
    df = df.astype("float32").round(2).astype("float64")
    d, c = df.index.get_level_values(0), df.index.get_level_values(1)
    df.index = pd.MultiIndex.from_arrays([pd.DatetimeIndex(d).strftime("%Y-%m-%d"), pd.Index(c).astype(str).str[:6]])
    return df.sort_index()


def as_frame(tech) -> pd.DataFrame:
    """测试 / 小数据可以传 {日期: {代码: {因子: 值}}},统一成上面的表。"""
    if isinstance(tech, pd.DataFrame):
        return tech
    rows = {(d, c): v for d, m in tech.items() for c, v in m.items()}
    df = pd.DataFrame.from_dict(rows, orient="index")
    df.index = pd.MultiIndex.from_tuples(df.index)
    return df.sort_index()


def _tech_day(tech: pd.DataFrame, d: str) -> pd.DataFrame:
    try:
        return tech.xs(d, level=0)
    except KeyError:
        return tech.iloc[0:0]


def _tech_dates(tech: pd.DataFrame) -> list[str]:
    return sorted(set(tech.index.get_level_values(0))) if len(tech) else []


def _sql_day(conn, d: str, factors: list[str]) -> pd.DataFrame:
    ph = ",".join("?" * len(factors))
    df = pd.read_sql(f"SELECT stock_id, factor_id, value FROM factor_values WHERE date=? AND factor_id IN ({ph})",
                     conn, params=[d, *factors])
    return df.pivot_table(index="stock_id", columns="factor_id", values="value", aggfunc="last") if len(df) else df


def scan(conn, factors: list[str], start: str, end: str, tech: dict, *, bad: float = 0.5, min_n: int = 200) -> dict:
    """逐天、逐因子算 SQLite vs factor_tech 截面 Spearman → {因子: {checked, median_corr, bad: [[日期, n, corr]]}}。"""
    tech = as_frame(tech)
    sid_of = {str(c)[:6]: int(i) for i, c in conn.execute("SELECT id, code FROM stocks").fetchall() if c}
    per: dict[str, list] = {f: [] for f in factors}
    for d in _tech_dates(tech):
        if not (start <= d <= end):
            continue
        s = _sql_day(conn, d, factors)
        if s is None or len(s) == 0:
            continue
        t = _tech_day(tech, d).copy()
        t.index = t.index.map(sid_of)
        t = t[t.index.notna()]
        t.index = t.index.astype(int)
        for f in factors:
            if f not in s.columns or f not in t.columns:
                continue
            a, b = s[f].align(t[f], join="inner")
            m = a.notna() & b.notna()
            if m.sum() < min_n:
                continue
            per[f].append((d, int(m.sum()), float(a[m].rank().corr(b[m].rank()))))
    out = {}
    for f, rows in per.items():
        if not rows:
            continue
        cs = pd.Series([c for _, _, c in rows])
        out[f] = {"checked": len(rows), "median_corr": round(float(cs.median()), 4),
                  "bad": [[d, n, round(c, 3)] for d, n, c in rows if not c >= bad]}
    return out


def merge_check(conn, fid: str, d: str) -> dict:
    """那天 SQLite 里的 fid 是不是按撞号合成公式写的:从最近的 factor_registry_bak_* 取当时的合成登记,重算比对。"""
    from scripts.factor_collision_cleanup import MATCH_TOL, expected_merge

    baks = sorted(r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'factor_registry_bak_%'"))
    if not baks:
        return {"factor_id": fid, "date": d, "note": "没有 factor_registry_bak_* 备份表"}
    row = conn.execute(f"SELECT name, category, formula FROM {baks[-1]} WHERE factor_id=?", (fid,)).fetchone()
    if not row or row[1] != "合成":
        return {"factor_id": fid, "date": d, "registry_backup": baks[-1], "note": "备份里这个编号不是合成因子"}
    meta = json.loads(row[2] or "{}")
    inputs = meta.get("inputs") or []
    weights = meta.get("weights") or ({f: 1.0 for f in inputs} if meta.get("method") == "equal" else None)
    if not weights:
        return {"factor_id": fid, "date": d, "registry_backup": baks[-1], "note": "登记里没有权重"}
    wide = {f: _sql_day(conn, d, [f]).T for f in weights}
    wide = {f: (w.rename(index={f: d}) if len(w) else pd.DataFrame()) for f, w in wide.items()}
    exp = expected_merge({f: w for f, w in wide.items() if len(w)}, weights)
    cur = _sql_day(conn, d, [fid])
    if exp.empty or not len(cur):
        return {"factor_id": fid, "date": d, "registry_backup": baks[-1], "note": "那天没有输入或没有值"}
    a, b = cur[fid].align(exp.loc[d], join="inner")
    m = a.notna() & b.notna()
    hit = ((a - b).abs() <= MATCH_TOL) & m
    return {"factor_id": fid, "date": d, "registry_backup": baks[-1], "merge": row[0], "method": meta.get("method"),
            "inputs": list(weights), "n": int(m.sum()), "match_frac": round(float(hit.sum() / max(1, m.sum())), 3),
            "corr_with_merge": round(float(a[m].rank().corr(b[m].rank())), 3) if m.sum() > 2 else None}


def parse_targets(spec: str, found: dict) -> list[tuple[str, str]]:
    if spec == "bad":
        return sorted({(f, d) for f, r in found.items() for d, _, _ in r["bad"]})
    out = []
    for part in spec.split(","):
        f, _, d = part.strip().partition(":")
        if not (f and d):
            raise SystemExit(f"--apply 格式是 bad 或 F016:2026-12-08,…;看不懂:{part}")
        out.append((f, d))
    return sorted(set(out))


def guard(targets: list[tuple[str, str]], *, allow: Optional[set] = None, pin: Optional[dict] = None,
          max_total: Optional[int] = None, max_per_factor: Optional[int] = None) -> list[str]:
    """写库前的停止条件:任何一条不满足就返回原因(非空就不写)。pin = {因子: {只允许的日子}}。"""
    why = []
    per: dict[str, int] = {}
    for f, d in targets:
        per[f] = per.get(f, 0) + 1
        if allow is not None and f not in allow:
            why.append(f"{f} 不在允许替换的因子里")
        if pin and f in pin and d not in pin[f]:
            why.append(f"{f} 只允许换 {sorted(pin[f])},出现了 {d}")
    if max_total is not None and len(targets) > max_total:
        why.append(f"坏日子合计 {len(targets)} > {max_total}")
    if max_per_factor is not None:
        why += [f"{f} 有 {n} 天 > {max_per_factor}" for f, n in per.items() if n > max_per_factor]
    return sorted(set(why))


def merge_gate(conn, targets: list[tuple[str, str]], gates: list[tuple[str, str]]) -> tuple[list, list]:
    """gates 里的 (因子, 日子) 只有确认是撞号合成写进去的(≥ MATCH_FRAC 股票吻合)才换,否则从 targets 去掉。"""
    from scripts.factor_collision_cleanup import MATCH_FRAC

    keep, notes = list(targets), []
    for f, d in gates:
        if (f, d) not in keep:
            continue
        r = merge_check(conn, f, d)
        ok = (r.get("match_frac") or 0) >= MATCH_FRAC
        notes.append({**r, "gate": "换" if ok else "不换(对不上合成值)"})
        if not ok:
            keep.remove((f, d))
    return keep, notes


def _pairs(spec: Optional[str]) -> list[tuple[str, str]]:
    out = []
    for part in (spec or "").split(","):
        f, _, d = part.strip().partition(":")
        if f and d:
            out.append((f, d))
    return out


def replace_all_plan(conn, factors: list[str], tech) -> dict:
    """整段替换(两边定义不同的因子,如 F023 / F031):SQLite 里有这个因子的每一天,只要 factor_tech 也有就换。
    factor_tech 没有的日子保持原值并报告天数。另给两边截面相关的中位数,看差多远。"""
    tech = as_frame(tech)
    have = set(_tech_dates(tech))
    sid_of = {str(c)[:6]: int(i) for i, c in conn.execute("SELECT id, code FROM stocks").fetchall() if c}
    targets, out = [], {}
    for f in factors:
        days = [r[0] for r in conn.execute(
            "SELECT DISTINCT date FROM factor_values WHERE factor_id=? ORDER BY date", (f,))]
        hit = [d for d in days if d in have]
        corrs = []
        for d in hit[:: max(1, len(hit) // 20)]:  # 抽约 20 天算相关
            a = _sql_day(conn, d, [f])
            b = _tech_day(tech, d).copy()
            b.index = b.index.map(sid_of)
            b = b[b.index.notna()]
            b.index = b.index.astype(int)
            if len(a) and f in a.columns and f in b.columns:
                x, y = a[f].align(b[f], join="inner")
                m = x.notna() & y.notna()
                if m.sum() > 50:
                    corrs.append(float(x[m].rank().corr(y[m].rank())))
        out[f] = {"sqlite_days": len(days), "first": days[0] if days else None, "last": days[-1] if days else None,
                  "replace_days": len(hit), "keep_days_no_tech": len(days) - len(hit),
                  "median_corr": round(float(np.median(corrs)), 3) if corrs else None}
        targets += [(f, d) for d in hit]
    return {"targets": targets, "summary": out}


def apply(db_path: str, targets: list[tuple[str, str]], tech: dict, *, tag: Optional[str] = None) -> dict:
    tag = tag or datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y%m%d")
    bv, bw = BAK_VALUES.format(tag), BAK_WIDE.format(tag)
    tech = as_frame(tech)
    have = set(_tech_dates(tech))
    conn = sqlite3.connect(db_path, timeout=60)
    try:
        conn.execute("PRAGMA busy_timeout=60000")
        for t in (bv, bw):
            if conn.execute("SELECT 1 FROM sqlite_master WHERE name=?", (t,)).fetchone():
                raise SystemExit(f"备份表 {t} 已存在,未写库,停下")
        sid_of = {str(c)[:6]: int(i) for i, c in conn.execute("SELECT id, code FROM stocks").fetchall() if c}
        missing = sorted({d for _, d in targets if d not in have})
        if missing:
            raise SystemExit(f"factor_tech 没有这些日子,未写库,停下:{missing[:5]}")
        has_wide = bool(conn.execute("SELECT 1 FROM sqlite_master WHERE name='factor_values_wide'").fetchone())
        res = {"backup_values": bv, "backup_wide": bw if has_wide else None, "targets": len(targets),
               "deleted": 0, "inserted": 0, "wide_updated": 0}
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(f"CREATE TABLE {bv} AS SELECT * FROM factor_values WHERE 0")
        if has_wide:
            conn.execute(f"CREATE TABLE {bw} AS SELECT * FROM factor_values_wide WHERE 0")
        wide_days = sorted({d for f, d in targets if f in WIDE})
        if has_wide:
            for d in wide_days:
                conn.execute(f"INSERT INTO {bw} SELECT * FROM factor_values_wide WHERE calc_date=?", (d,))
        for f, d in targets:
            conn.execute(f"INSERT INTO {bv} SELECT * FROM factor_values WHERE factor_id=? AND date=?", (f, d))
            res["deleted"] += conn.execute("DELETE FROM factor_values WHERE factor_id=? AND date=?", (f, d)).rowcount
            vals = _tech_day(tech, d)[f].dropna() if f in tech.columns else pd.Series(dtype=float)
            rows = [(sid_of[c], d, f, float(v)) for c, v in vals.items() if c in sid_of]
            conn.executemany("INSERT INTO factor_values (stock_id, date, factor_id, value) VALUES (?,?,?,?)", rows)
            res["inserted"] += len(rows)
            if has_wide and f in WIDE:
                col = WIDE[f]
                conn.execute(f"UPDATE factor_values_wide SET {col}=NULL WHERE calc_date=?", (d,))
                conn.executemany(f"UPDATE factor_values_wide SET {col}=? WHERE stock_id=? AND calc_date=?",
                                 [(v, s, dd) for s, dd, _, v in rows])
                res["wide_updated"] += len(rows)
        res["backup_rows"] = conn.execute(f"SELECT COUNT(*) FROM {bv}").fetchone()[0]
        conn.commit()
        return res
    except BaseException:
        if conn.in_transaction:
            conn.rollback()
        raise
    finally:
        conn.close()


def restore(db_path: str, tag: str) -> dict:
    """按备份表把动过的 (因子, 日期) 原样恢复(先删现值再插回备份;宽表整行换回)。"""
    bv, bw = BAK_VALUES.format(tag), BAK_WIDE.format(tag)
    conn = sqlite3.connect(db_path, timeout=60)
    try:
        conn.execute("PRAGMA busy_timeout=60000")
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name=?", (bv,)).fetchone():
            raise SystemExit(f"没有备份表 {bv}")
        keys = conn.execute(f"SELECT DISTINCT factor_id, date FROM {bv}").fetchall()
        conn.execute("BEGIN IMMEDIATE")
        n = 0
        for f, d in keys:
            conn.execute("DELETE FROM factor_values WHERE factor_id=? AND date=?", (f, d))
            n += conn.execute(f"INSERT INTO factor_values SELECT * FROM {bv} WHERE factor_id=? AND date=?",
                              (f, d)).rowcount
        w = 0
        if conn.execute("SELECT 1 FROM sqlite_master WHERE name=?", (bw,)).fetchone():
            for (d,) in conn.execute(f"SELECT DISTINCT calc_date FROM {bw}").fetchall():
                conn.execute("DELETE FROM factor_values_wide WHERE calc_date=?", (d,))
                w += conn.execute(f"INSERT INTO factor_values_wide SELECT * FROM {bw} WHERE calc_date=?",
                                  (d,)).rowcount
        conn.commit()
        return {"restored_keys": len(keys), "values_rows": n, "wide_rows": w}
    except BaseException:
        if conn.in_transaction:
            conn.rollback()
        raise
    finally:
        conn.close()


def main(argv=None, loader: Callable = arctic_loader) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--db", default=config.DB_PATH)
    ap.add_argument("--factors", default=None, help="逗号分隔,默认 factor_tech 里除 F023 / F031 外全部")
    ap.add_argument("--start", default=None, help="默认今天往前 400 天")
    ap.add_argument("--end", default=None)
    ap.add_argument("--bad", type=float, default=0.5)
    ap.add_argument("--min-n", type=int, default=200)
    ap.add_argument("--show", type=int, default=12, help="每个因子最多列出几个坏日子")
    ap.add_argument("--merge-check", default=None, help="只读诊断,如 F016:2026-12-08")
    ap.add_argument("--apply", default=None, help="bad = 预览里的坏日子;或 F016:2026-12-08,…")
    ap.add_argument("--restore", default=None, help="备份表日期后缀,如 20261211")
    ap.add_argument("--allow", default=None, help="只允许替换这些因子(逗号分隔),出现别的就不写")
    ap.add_argument("--pin", default=None, help="F016:2026-12-08 = 这个因子只允许换这些日子,出现别的就不写")
    ap.add_argument("--merge-gate", default=None, help="F016:2026-12-08 = 确认是撞号合成写进去的才换,否则跳过这一天")
    ap.add_argument("--max-total", type=int, default=None)
    ap.add_argument("--max-per-factor", type=int, default=None)
    ap.add_argument("--replace-all", default=None, help="F023,F031 = SQLite 里这些因子的全部历史换成 factor_tech(默认只预览)")
    ap.add_argument("--yes", action="store_true", help="和 --replace-all 一起用才写库")
    ap.add_argument("--tag", default=None, help="备份表后缀,默认北京今天;同一天跑第二次写库要换一个")
    a = ap.parse_args(argv)

    if a.restore:
        print(json.dumps(restore(a.db, a.restore), ensure_ascii=False))
        return 0
    if a.merge_check:
        conn = sqlite3.connect(f"file:{a.db}?mode=ro", uri=True, timeout=30)
        try:
            for part in a.merge_check.split(","):
                f, _, d = part.strip().partition(":")
                print(json.dumps(merge_check(conn, f, d), ensure_ascii=False))
        finally:
            conn.close()
        print("只读:未写库")
        return 0

    if a.replace_all:
        facs = [f.strip() for f in a.replace_all.split(",") if f.strip()]
        conn = sqlite3.connect(f"file:{a.db}?mode=ro", uri=True, timeout=30)
        try:
            span = conn.execute(f"SELECT MIN(date), MAX(date) FROM factor_values WHERE factor_id IN "
                                f"({','.join('?' * len(facs))})", facs).fetchone()
            if not span[0]:
                print("SQLite 里没有这些因子,未写库")
                return 0
            tech = loader(span[0], span[1], facs)
            plan = replace_all_plan(conn, facs, tech)
        finally:
            conn.close()
        for f, r in plan["summary"].items():
            print(json.dumps({"factor_id": f, **r}, ensure_ascii=False))
        if not a.yes:
            print("预览:未写库(加 --yes 才写)")
            return 0
        print(json.dumps(apply(a.db, plan["targets"], tech, tag=a.tag), ensure_ascii=False))
        return 0

    factors = a.factors.split(",") if a.factors else default_factors()  # 明确点名 F023 / F031 时也查(换过之后两边同口径)
    end = a.end or datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y-%m-%d")
    start = a.start or (pd.Timestamp(end) - pd.Timedelta(days=400)).strftime("%Y-%m-%d")
    tech = loader(start, end, factors)
    conn = sqlite3.connect(f"file:{a.db}?mode=ro", uri=True, timeout=30)
    try:
        found = scan(conn, factors, start, end, tech, bad=a.bad, min_n=a.min_n)
    finally:
        conn.close()
    total = 0
    for f, r in found.items():
        total += len(r["bad"])
        print(json.dumps({"factor_id": f, "checked_days": r["checked"], "median_corr": r["median_corr"],
                          "bad_days": len(r["bad"]), "bad": r["bad"][:a.show]}, ensure_ascii=False))
    print(json.dumps({"区间": [start, end], "因子数": len(found), "坏日子合计": total, "阈值": a.bad}, ensure_ascii=False))
    if not a.apply:
        print("预览:未写库(加 --apply bad 或 --apply F016:2026-12-08 才写)")
        return 0
    targets = parse_targets(a.apply, found)
    if a.merge_gate:
        conn = sqlite3.connect(f"file:{a.db}?mode=ro", uri=True, timeout=30)
        try:
            targets, notes = merge_gate(conn, targets, _pairs(a.merge_gate))
        finally:
            conn.close()
        for n in notes:
            print(json.dumps(n, ensure_ascii=False))
    pin: dict = {}
    for f, d in _pairs(a.pin):
        pin.setdefault(f, set()).add(d)
    why = guard(targets, allow=set(a.allow.split(",")) if a.allow else None, pin=pin or None,
                max_total=a.max_total, max_per_factor=a.max_per_factor)
    if why:
        print(json.dumps({"停止": why}, ensure_ascii=False))
        print("停止条件不满足,未写库")
        return 2
    if not targets:
        print("没有要替换的日子,未写库")
        return 0
    print(json.dumps(apply(a.db, targets, tech, tag=a.tag), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
