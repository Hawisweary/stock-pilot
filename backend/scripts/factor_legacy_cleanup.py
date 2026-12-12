#!/usr/bin/env python3
"""因子挖掘 / 表达式 / 合成 / 因子组合的旧数据收尾(默认只预览;--apply 备份后写库;--restore TAG 恢复)。

12/9 修了几处老 bug,代码改了,已经写进库里的旧数据不会自己变。本脚本只处理 factor_collision_cleanup.py
没覆盖的部分(那个脚本管"合成"类别的撞号和重复登记):

1. 旧 GP 因子:以前因子挖掘的"适应度"从来没有意义(每个公式只算最新一天,IC 为空,记录里 mean_ic = −999),
   前 5 名都登记成因子。认定:factor_gp_runs 里没有 factor_gp_run_details 记录的那些运行(新代码每次都记)
   登记的因子,加上 factor_expressions 里名字是 gp_<数字>(新代码是 gp_<名次>_<月日>)的。
2. 撞号的表达式因子(含 1 里的):旧分配法用"登记表最大编号 + 1",表达式因子拿到了 F025–F029 这类内置技术
   因子编号(开发机 5/31 那次 GP 就是),算的那天把同编号的技术因子值覆盖了。处理:登记改回内置名字、
   删 factor_expressions 那一行;被覆盖的行:运行日及之前最近两个有值的日子里,按旧 GP 的算法(SQLite 价格,
   Ref / Delta 新旧两种语义)重算公式,和库里值一模一样的行(某天 ≥ 20 行才认),换成 ArcticDB factor_tech
   当天的值(没有就只删)。
3. 用到 Ref / Delta 的表达式因子:引擎以前 Ref 取的是未来值,最新一天 Ref(x, n) = x、Delta = 0,
   库里这些因子的值都是错的。处理:删掉全部旧值,按修好的引擎重算最新一天。
4. 旧口径的合成因子(F900+、"合成"类别、登记的公式里没有 standardize):原始值直接相加(量纲大的因子
   主导)、权重取 |IR|。处理:删值,登记保留(下次手动合成沿用编号重写)。
5. 旧的因子组合(formula_json 里没有 weights_mode):回填历史用了一套固定权重(IC_IR / 滚动最优有前视)、
   原始值相加。处理:按新代码重新计算(逐日滚动定权 / 截面标准化;输出编号落在内置段的换成 F900+)。

写库:先建备份表 factor_values_legacy_bak_<北京日期>(删掉的值),整表备份
factor_registry / factor_expressions / factor_combinations 到 *_legacy_bak_<日期>(已存在就拒绝);
删改在一个短事务里;之后的重算(3、5)在事务外逐个做。动了哪些编号记到
backend/data/backups/factor_legacy_cleanup_<日期>.json,--restore 按它恢复。

    cd backend && python scripts/factor_legacy_cleanup.py                  # 只预览
    cd backend && python scripts/factor_legacy_cleanup.py --apply          # 备份后写库 + 重算
    cd backend && python scripts/factor_legacy_cleanup.py --restore 20261218
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import config  # noqa: E402
from services.factor_factory import BUILTIN_FACTORS  # noqa: E402
from services.factor_ids import is_builtin_id  # noqa: E402

BUILTIN = {fid: (name, cat, formula) for fid, name, cat, formula in BUILTIN_FACTORS}
REF_RE = re.compile(r"\b(Ref|Delta)\s*\(")
OLD_GP_NAME = re.compile(r"gp_\d+")
TOL = 0.0051
BACKUP_DIR = Path(__file__).resolve().parents[1] / "data" / "backups"
TABLES = ("factor_registry", "factor_expressions", "factor_combinations")


def _has_table(conn, name: str) -> bool:
    return bool(conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone())


def _count(conn, fid: str) -> int:
    return conn.execute("SELECT COUNT(*) FROM factor_values WHERE factor_id=?", (fid,)).fetchone()[0]


def old_gp_factors(conn) -> dict[str, str]:
    """factor_id -> 来源说明。"""
    out: dict[str, str] = {}
    if _has_table(conn, "factor_gp_runs"):
        detailed = set()
        if _has_table(conn, "factor_gp_run_details"):
            detailed = {r[0] for r in conn.execute("SELECT run_id FROM factor_gp_run_details")}
        for rid, created, cj in conn.execute("SELECT id, created_at, candidates_json FROM factor_gp_runs"):
            if rid in detailed:
                continue
            try:
                cands = json.loads(cj or "[]")
            except ValueError:
                continue
            for c in cands if isinstance(cands, list) else []:
                if isinstance(c, dict) and c.get("factor_id"):
                    out.setdefault(c["factor_id"], f"旧 GP 运行 #{rid}({created})")
    if _has_table(conn, "factor_expressions"):
        for fid, name in conn.execute("SELECT factor_id, name FROM factor_expressions"):
            if OLD_GP_NAME.fullmatch(name or ""):
                out.setdefault(fid, f"名字 {name}(旧 GP 命名)")
    return out


def _run_date(conn, fid: str) -> str | None:
    """表达式因子算的那天(UTC created_at 的日期 + 1 天,北京时间可能已是次日)。"""
    if not _has_table(conn, "factor_expressions"):
        return None
    r = conn.execute("SELECT created_at FROM factor_expressions WHERE factor_id=?", (fid,)).fetchone()
    if not r or not r[0]:
        return None
    return (datetime.fromisoformat(str(r[0])[:19]) + timedelta(days=1)).strftime("%Y-%m-%d")


def candidate_dates(conn, fid: str, extra: str | None = None) -> list[str]:
    """撞号表达式因子可能写过的日子:运行日及之前最近两个有该编号值的日子。"""
    upto = extra or _run_date(conn, fid)
    if not upto:
        return []
    return [r[0] for r in conn.execute(
        "SELECT DISTINCT date FROM factor_values WHERE factor_id=? AND date<=? ORDER BY date DESC LIMIT 2",
        (fid, upto))]


def plan(conn) -> dict:
    gp = old_gp_factors(conn)
    exprs = {}
    if _has_table(conn, "factor_expressions"):
        exprs = {fid: (name, formula, kind) for fid, name, formula, kind in
                 conn.execute("SELECT factor_id, name, formula, kind FROM factor_expressions")}
    collided, gp_drop, lookahead = [], [], []
    for fid in sorted(set(gp) | set(exprs)):
        name, formula, kind = exprs.get(fid, (None, None, None))
        if is_builtin_id(fid) and fid in BUILTIN:
            cand = candidate_dates(conn, fid)
            rows, stats = gp_written_rows(conn, fid, formula, cand) if formula else ({}, {})
            collided.append({"factor_id": fid, "registered_as": name, "builtin_name": BUILTIN[fid][0],
                             "why": gp.get(fid, "表达式因子撞号"), "formula": formula, "candidate_dates": cand,
                             "match_check": stats, "overwritten": {d: len(v) for d, v in rows.items()}, "_rows": rows})
        elif fid in gp:
            gp_drop.append({"factor_id": fid, "name": name, "why": gp[fid], "values": _count(conn, fid)})
        elif formula and kind != "cross_section" and REF_RE.search(formula):
            lookahead.append({"factor_id": fid, "name": name, "formula": formula, "values": _count(conn, fid)})
    merged = []
    combo_outs = set()
    combos = []
    if _has_table(conn, "factor_combinations"):
        for cid, name, method, out, fj in conn.execute(
                "SELECT id, name, weight_method, output_factor_id, formula_json FROM factor_combinations"):
            if out:
                combo_outs.add(out)
            try:
                f = json.loads(fj or "{}")
            except ValueError:
                f = {}
            if out and not f.get("weights_mode"):
                combos.append({"combination_id": cid, "name": name, "method": method, "output_factor_id": out,
                               "values": _count(conn, out), "builtin_output_id": is_builtin_id(out)})
    for fid, name, formula in conn.execute(
            "SELECT factor_id, name, formula FROM factor_registry WHERE category='合成'"):
        if is_builtin_id(fid) or fid in combo_outs:
            continue  # 内置段的归 factor_collision_cleanup;因子组合的输出在 5 里重算
        try:
            meta = json.loads(formula or "{}")
        except ValueError:
            meta = {}
        if isinstance(meta, dict) and not meta.get("standardize"):
            n = _count(conn, fid)
            if n:
                merged.append({"factor_id": fid, "name": name, "method": meta.get("method"), "values": n})
    return {"collided_expr": collided, "old_gp_drop": gp_drop, "lookahead_expr": lookahead,
            "old_merged": merged, "old_combos": combos}


def _factor_tech_rows(fid: str, dates: list[str], code_to_sid: dict, lib=None) -> list[tuple] | None:
    try:
        import importlib.util

        spec = importlib.util.spec_from_file_location("factor_collision_cleanup",
                                                      Path(__file__).with_name("factor_collision_cleanup.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod.replacement_rows(fid, dates, code_to_sid, lib)
    except Exception:  # noqa: BLE001 —— 没有 ArcticDB:只报不改值
        return None


MIN_MATCH = 20  # 和旧 GP 算法的值一模一样的行至少这么多
PLACEBO_X = 5   # 且至少是"拿同一组算出值去对前一个有值日子"的巧合匹配数的 5 倍(值保留 2 位、集中在 0 附近,
                # 5000 只里随便就有几十行巧合相等;开发机 F027 / F028 不加这条会被误认)


def gp_written_rows(conn, fid: str, formula: str, dates: list[str]) -> tuple[dict[str, list[int]], dict]:
    """日期 -> 被旧 GP 写过的 stock_id。按旧引擎的口径重算公式(SQLite adj_close;Ref / Delta 旧语义 = 取当天值,
    Delta 恒 0)和修好后的口径,保留 2 位小数,和库里值一模一样的行算被覆盖。旧语义算出来全是同一个数
    (如 Delta(...)/... 恒 0)的认不出,跳过。"""
    import numpy as np

    from services.factor_gp import eval_panel, load_panel

    old_formula = re.sub(r"\b(Ref|Delta)\(([^,()]+),\s*\d+\)", r"\1(\2, 0)", formula)
    out: dict[str, list[int]] = {}
    stats: dict[str, dict] = {}
    sid_of = {str(c): int(i) for i, c in conn.execute("SELECT id, code FROM stocks") if c}
    for d in dates:
        try:
            panel = load_panel(history_days=80, end=d, engine="sqlite")
        except Exception:  # noqa: BLE001
            continue
        if not panel or d not in panel["adj_close"].index:
            continue
        def _stored(day):
            return {sid: v for sid, v in conn.execute(
                "SELECT stock_id, value FROM factor_values WHERE factor_id=? AND date=? AND value IS NOT NULL",
                (fid, day))}

        stored = _stored(d)
        prev = conn.execute("SELECT MAX(date) FROM factor_values WHERE factor_id=? AND date<?", (fid, d)).fetchone()[0]
        placebo = _stored(prev) if prev else {}
        hit: set[int] = set()
        base = 0
        for f in {formula, old_formula}:
            try:
                row = eval_panel(f, panel).loc[d]
            except Exception:  # noqa: BLE001
                continue
            row = row[np.isfinite(row)]
            if row.round(6).nunique() <= 1:
                continue
            for code, v in row.items():
                sid = sid_of.get(code)
                if sid in stored and abs(stored[sid] - round(float(v), 2)) <= TOL:
                    hit.add(sid)
                if sid in placebo and abs(placebo[sid] - round(float(v), 2)) <= TOL:
                    base += 1
        if len(hit) >= MIN_MATCH and len(hit) >= PLACEBO_X * max(1, base):
            out[d] = sorted(hit)
        stats[d] = {"match": len(hit), "placebo": base}
    return out, stats


def _tag() -> str:
    return datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y%m%d")


def apply(db_path: str, p: dict, *, tag: str | None = None, lib=None, recompute: bool = True) -> dict:
    tag = tag or _tag()
    bak_vals = f"factor_values_legacy_bak_{tag}"
    record_path = BACKUP_DIR / f"factor_legacy_cleanup_{tag}.json"
    if record_path.exists():
        raise SystemExit(f"记录文件 {record_path} 已存在,未写库,停下")
    conn = sqlite3.connect(db_path, timeout=60)
    try:
        conn.execute("PRAGMA busy_timeout=60000")
        for t in [bak_vals] + [f"{t}_legacy_bak_{tag}" for t in TABLES]:
            if conn.execute("SELECT 1 FROM sqlite_master WHERE name=?", (t,)).fetchone():
                raise SystemExit(f"备份表 {t} 已存在,未写库,停下")
        code_to_sid = {str(c): int(i) for i, c in conn.execute("SELECT id, code FROM stocks") if c}
        # 撞号表达式因子:被旧 GP 写过的行,事务外先读好 factor_tech 当天的值(没有就只删)
        repl: dict[str, dict] = {}
        for it in p["collided_expr"]:
            rows = it.get("_rows") or {}
            tech = _factor_tech_rows(it["factor_id"], sorted(rows), code_to_sid, lib) if rows else []
            want = {(sid, d): v for sid, d, _, v in (tech or [])}
            repl[it["factor_id"]] = {
                "rows": rows,
                "insert": [(sid, d, it["factor_id"], want[(sid, d)]) for d, sids in rows.items()
                           for sid in sids if (sid, d) in want],
                **({"note": "没有 ArcticDB factor_tech:被覆盖的行只删不补"} if rows and tech is None else {}),
            }
        touched: dict[str, dict] = {}  # factor_id -> {"mode": "all"|"dates", "dates": [...]}
        conn.execute("BEGIN IMMEDIATE")
        for t in TABLES:
            if _has_table(conn, t):
                conn.execute(f"CREATE TABLE {t}_legacy_bak_{tag} AS SELECT * FROM {t}")
        conn.execute(f"CREATE TABLE {bak_vals} AS SELECT * FROM factor_values WHERE 0")

        def drop_all(fid):
            conn.execute(f"INSERT INTO {bak_vals} SELECT * FROM factor_values WHERE factor_id=?", (fid,))
            n = conn.execute("DELETE FROM factor_values WHERE factor_id=?", (fid,)).rowcount
            touched[fid] = {"mode": "all"}
            return n

        res: dict = {"backup_values": bak_vals, "collided_expr": {}, "old_gp_drop": {}, "lookahead_expr": {},
                     "old_merged": {}, "old_combos": {}}
        for it in p["collided_expr"]:
            fid = it["factor_id"]
            r = repl[fid]
            deleted = 0
            for d, sids in r["rows"].items():
                for sid in sids:
                    conn.execute(f"INSERT INTO {bak_vals} SELECT * FROM factor_values "
                                 "WHERE factor_id=? AND date=? AND stock_id=?", (fid, d, sid))
                    deleted += conn.execute("DELETE FROM factor_values WHERE factor_id=? AND date=? AND stock_id=?",
                                            (fid, d, sid)).rowcount
            if r["insert"]:
                conn.executemany("INSERT INTO factor_values (stock_id, date, factor_id, value) VALUES (?,?,?,?)",
                                 r["insert"])
            if r["rows"]:
                touched[fid] = {"mode": "rows", "rows": r["rows"]}
            name, cat, formula = BUILTIN[fid]
            conn.execute("UPDATE factor_registry SET name=?, category=?, formula=? WHERE factor_id=?",
                         (name, cat, formula, fid))
            conn.execute("DELETE FROM factor_expressions WHERE factor_id=?", (fid,))
            res["collided_expr"][fid] = {"rows_deleted": deleted, "rows_from_factor_tech": len(r["insert"]),
                                         **({"note": r["note"]} if r.get("note") else {})}
        for it in p["old_gp_drop"]:
            fid = it["factor_id"]
            res["old_gp_drop"][fid] = drop_all(fid)
            conn.execute("DELETE FROM factor_registry WHERE factor_id=?", (fid,))
            if _has_table(conn, "factor_expressions"):
                conn.execute("DELETE FROM factor_expressions WHERE factor_id=?", (fid,))
        for it in p["lookahead_expr"]:
            res["lookahead_expr"][it["factor_id"]] = {"deleted": drop_all(it["factor_id"])}
        for it in p["old_merged"]:
            res["old_merged"][it["factor_id"]] = drop_all(it["factor_id"])
        for it in p["old_combos"]:
            out = it["output_factor_id"]
            if not is_builtin_id(out):  # 内置段的输出编号不动它的值(那是内置因子的),重算时换新编号
                conn.execute(f"INSERT INTO {bak_vals} SELECT * FROM factor_values WHERE factor_id=?", (out,))
                touched[out] = {"mode": "all"}
            elif out in BUILTIN:  # 撞号的组合输出:登记改回内置名字(重算后组合用新的 F900+ 编号)
                name, cat, formula = BUILTIN[out]
                conn.execute("UPDATE factor_registry SET name=?, category=?, formula=? WHERE factor_id=?",
                             (name, cat, formula, out))
        res["backup_rows"] = conn.execute(f"SELECT COUNT(*) FROM {bak_vals}").fetchone()[0]
        conn.commit()
    except BaseException:
        if conn.in_transaction:
            conn.rollback()
        raise
    finally:
        conn.close()

    record = {"tag": tag, "db": db_path, "touched": touched,
              "recomputed_expr": [it["factor_id"] for it in p["lookahead_expr"]],
              "combos": [it["combination_id"] for it in p["old_combos"]], "result": res}
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    record_path.write_text(json.dumps(record, ensure_ascii=False, indent=1))
    if recompute and Path(db_path).resolve() != Path(config.DB_PATH).resolve():
        res["recompute_skipped"] = "--db 不是 config.DB_PATH:重算函数写的是 config.DB_PATH,这里不重算"
        recompute = False
    if recompute:
        from services.factor_combinations import materialize_combination
        from services.factor_expression import compute_expression

        for it in p["lookahead_expr"]:
            out = compute_expression(it["formula"], it["name"], factor_id=it["factor_id"])
            res["lookahead_expr"][it["factor_id"]]["recomputed"] = out.get("computed", out.get("error"))
        for it in p["old_combos"]:
            out = materialize_combination(it["combination_id"])
            res["old_combos"][it["combination_id"]] = {k: out.get(k) for k in
                                                       ("output_factor_id", "dates", "weights_mode", "error")}
        record["result"] = res
        record_path.write_text(json.dumps(record, ensure_ascii=False, indent=1))
    res["record"] = str(record_path)
    return res


def restore(db_path: str, tag: str) -> dict:
    rec = json.loads((BACKUP_DIR / f"factor_legacy_cleanup_{tag}.json").read_text())
    bak_vals = f"factor_values_legacy_bak_{tag}"
    conn = sqlite3.connect(db_path, timeout=60)
    try:
        conn.execute("PRAGMA busy_timeout=60000")
        conn.execute("BEGIN IMMEDIATE")
        # 重算 / 重新计算写进去的值先删掉(因子组合重算可能换了新编号:按备份的组合表找出新编号)
        new_outs = set()
        if _has_table(conn, "factor_combinations") and rec["combos"]:
            ph = ",".join("?" * len(rec["combos"]))
            new_outs = {r[0] for r in conn.execute(
                f"SELECT output_factor_id FROM factor_combinations WHERE id IN ({ph})", rec["combos"]) if r[0]}
        for fid, t in rec["touched"].items():
            if t["mode"] == "all":
                conn.execute("DELETE FROM factor_values WHERE factor_id=?", (fid,))
            else:  # rows:只删当时换进去的那些行
                for d, sids in t["rows"].items():
                    for sid in sids:
                        conn.execute("DELETE FROM factor_values WHERE factor_id=? AND date=? AND stock_id=?",
                                     (fid, d, sid))
        for fid in new_outs - set(rec["touched"]):
            if not is_builtin_id(fid):
                conn.execute("DELETE FROM factor_values WHERE factor_id=?", (fid,))
        conn.execute(f"INSERT OR REPLACE INTO factor_values SELECT * FROM {bak_vals}")
        for t in TABLES:
            bak = f"{t}_legacy_bak_{tag}"
            if _has_table(conn, bak):
                conn.execute(f"DELETE FROM {t}")
                conn.execute(f"INSERT INTO {t} SELECT * FROM {bak}")
        conn.commit()
        return {"restored_values": conn.execute(f"SELECT COUNT(*) FROM {bak_vals}").fetchone()[0],
                "tables": list(TABLES)}
    except BaseException:
        if conn.in_transaction:
            conn.rollback()
        raise
    finally:
        conn.close()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--db", default=config.DB_PATH)
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--apply", action="store_true", help="备份后写库并重算(不加只预览)")
    g.add_argument("--restore", metavar="TAG", help="按 backend/data/backups/factor_legacy_cleanup_<TAG>.json 恢复")
    args = ap.parse_args(argv)
    if args.restore:
        print(json.dumps(restore(args.db, args.restore), ensure_ascii=False))
        return 0
    conn = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True, timeout=30)
    try:
        p = plan(conn)
    finally:
        conn.close()
    titles = {"collided_expr": "1+2 撞号的表达式因子(登记改回内置名、被覆盖的日子换 factor_tech 值)",
              "old_gp_drop": "1 旧 GP 因子(F900+ 等非内置编号:删值、删登记)",
              "lookahead_expr": "3 用到 Ref / Delta 的表达式因子(删旧值、按修好的引擎重算最新一天)",
              "old_merged": "4 旧口径合成因子(删值、留登记)",
              "old_combos": "5 旧的因子组合(按新代码重新计算)"}
    for k, title in titles.items():
        print(f"{title}:{len(p[k])} 个")
        for it in p[k]:
            print("  " + json.dumps({a: b for a, b in it.items() if not a.startswith("_")}, ensure_ascii=False))
    if not args.apply:
        print("预览:未写库(加 --apply 才写)")
        return 0
    print(json.dumps(apply(args.db, p), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
