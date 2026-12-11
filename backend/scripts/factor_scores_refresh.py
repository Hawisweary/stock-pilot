#!/usr/bin/env python3
"""基本面评分(factor_scores)全市场重算:默认只预览;--apply TAG 备份后写库;--restore TAG 恢复。

为什么要:7/12 提交 9d669c5 下线 app.py 旧调度循环时,"周一 09:00 每周评分重算"一起没了,每日流水线里
没有对应的一步("基本面基准"只刷内存缓存)。之后 factor_scores 只有手动"重算 V5" / 抓取 / 新股入库才写,
最新一批大多停在年中,当时年报营收、净利还没补全,成长分、动量分几乎全是默认值 50。
七维的"基本面分"(comprehensive_scores.fundamental_score)每天由"维度同步"抄各股最新一行 composite_score,
所以一直是旧分。影响:因子 F002、条件选股基本面筛选、个股页 / 报告。**不影响 V5 选股**(V5 的基本面档位读
stock_v5_metrics)、策略、回测、模拟盘、ML。

做法和"重算 V5"按钮的基本面部分一样:FactorEngine.calculate_all(全部在册股票),calc_date = 本机今天。
注意后端进程时区是北京(config.PROCESS_TZ),"今天"按北京算,周末也照写(factor_scores 历来有周末日期)。
预览在内存里算、不写;写库时:
  1. 记下两个日期:factor_scores 写入日 = 北京今天;评分表日 = comprehensive_scores 最新一天(最近交易日)
  2. 备份 factor_scores 里写入日的行 → factor_scores_refresh_bak_<TAG>(正常 0 行);
     备份评分表日的 (stock_id, fundamental_score) → comprehensive_fund_bak_<TAG>;两个日期 → factor_scores_refresh_meta_<TAG>
  3. calculate_all(写 factor_scores,写入日)
  4. 一个事务里把新 composite_score 写进评分表日已有的行(只 UPDATE,不新增行)。
     必须直接写:"维度同步"只在源数据过期时才覆盖已有的基本面分,新算的不算过期,不会自己覆盖。
之后的评分日:新行的基本面分要么从最新 factor_scores 补、要么沿用上一行,两种都是新分。
恢复:删掉写入日的 factor_scores 行、放回备份的行,评分表日的 fundamental_score 按备份改回。

    cd backend && ../venv-quant/bin/python scripts/factor_scores_refresh.py                 # 只预览
    cd backend && ../venv-quant/bin/python scripts/factor_scores_refresh.py --apply 20261212
    cd backend && ../venv-quant/bin/python scripts/factor_scores_refresh.py --restore 20261212
"""
from __future__ import annotations

import argparse
import re
import sqlite3
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from db_util import connect_db  # noqa: E402

DIMS = ("growth_score", "momentum_score", "value_score", "profitability_score", "safety_score")


def _today() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def _tag_ok(tag: str) -> str:
    if not re.fullmatch(r"\d{8}[a-z]?", tag or ""):
        raise SystemExit(f"TAG 要像 20261212(或 20261212b),收到 {tag!r}")
    return tag


def _exists(conn, name: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def compute_new(conn) -> dict[int, dict]:
    """内存里按现在的数据算全市场基本面分(和 calculate_all 同公式),不写库。"""
    from services.factor_engine import FACTOR_META, FactorEngine

    e = FactorEngine(conn)
    weights = e._load_weights()
    ids = e._active_stock_ids()
    allm = e._get_all_metrics(ids)
    info = e._load_stocks_info(ids)
    out = {}
    for sid in ids:
        m = allm.get(sid, {})
        peers = e._peer_metrics(sid, allm, info)
        s = {
            "quality": e._calc_quality(m, peers)[1],
            "growth": e._calc_growth(m, peers)[1],
            "value": e._calc_value(m, peers)[1],
            "momentum": e._calc_fundamental_momentum(m, peers)[1],
            "risk": e._calc_risk(m, peers)[1],
        }
        comp = round(sum(s[k] * weights.get(k, FACTOR_META[k]["weight_default"]) for k in FACTOR_META), 2)
        out[sid] = {"profitability_score": s["quality"], "growth_score": s["growth"], "value_score": s["value"],
                    "momentum_score": s["momentum"], "safety_score": s["risk"], "composite_score": comp}
    return out


def latest_stored(conn) -> dict[int, dict]:
    rows = conn.execute(
        f"""SELECT fs.stock_id, fs.calc_date, fs.composite_score, {', '.join('fs.' + d for d in DIMS)}
            FROM factor_scores fs JOIN (SELECT stock_id, MAX(calc_date) md FROM factor_scores GROUP BY stock_id) t
              ON t.stock_id = fs.stock_id AND t.md = fs.calc_date""").fetchall()
    return {r["stock_id"]: dict(r) for r in rows}


def _rank(vals: list[float]) -> list[float]:
    order = sorted(range(len(vals)), key=lambda i: vals[i])
    r = [0.0] * len(vals)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and vals[order[j + 1]] == vals[order[i]]:
            j += 1
        for k in range(i, j + 1):
            r[order[k]] = (i + j) / 2
        i = j + 1
    return r


def _spearman(a: list[float], b: list[float]) -> float | None:
    if len(a) < 3:
        return None
    ra, rb = _rank(a), _rank(b)
    ma, mb = sum(ra) / len(ra), sum(rb) / len(rb)
    cov = sum((x - ma) * (y - mb) for x, y in zip(ra, rb))
    va = sum((x - ma) ** 2 for x in ra) ** 0.5
    vb = sum((y - mb) ** 2 for y in rb) ** 0.5
    return round(cov / (va * vb), 3) if va and vb else None


def _comp_date(conn) -> str | None:
    return conn.execute("SELECT MAX(calc_date) FROM comprehensive_scores").fetchone()[0]


def preview(conn) -> dict:
    today = _today()
    comp_date = _comp_date(conn)
    t0 = time.time()
    new = compute_new(conn)
    secs = round(time.time() - t0, 1)
    old = latest_stored(conn)
    common = [s for s in new if s in old and old[s]["composite_score"] is not None]
    at50 = lambda rows, d: sum(1 for r in rows if r.get(d) is not None and abs(r[d] - 50) < 0.01)  # noqa: E731
    diffs = sorted(abs(new[s]["composite_score"] - old[s]["composite_score"]) for s in common)
    q = lambda p: round(diffs[min(len(diffs) - 1, int(p * len(diffs)))], 1) if diffs else None  # noqa: E731
    top_n = max(1, len(common) // 10)
    top_old = set(sorted(common, key=lambda s: -old[s]["composite_score"])[:top_n])
    top_new = set(sorted(common, key=lambda s: -new[s]["composite_score"])[:top_n])
    dates = {}
    for r in old.values():
        dates[r["calc_date"][:7]] = dates.get(r["calc_date"][:7], 0) + 1
    return {
        "factor_scores_write_date": today,
        "factor_scores_rows_on_write_date": conn.execute(
            "SELECT COUNT(*) FROM factor_scores WHERE calc_date=?", (today,)).fetchone()[0],
        "comprehensive_date": comp_date,
        "comprehensive_rows_on_date": conn.execute(
            "SELECT COUNT(*) FROM comprehensive_scores WHERE calc_date=?", (comp_date,)).fetchone()[0],
        "stocks": len(new), "seconds": secs,
        "stored_latest_by_month": dict(sorted(dates.items(), reverse=True)[:4]),
        "at_50_old": {d: at50(old.values(), d) for d in DIMS},
        "at_50_new": {d: at50(new.values(), d) for d in DIMS},
        "composite_abs_change": {"p50": q(0.5), "p90": q(0.9), "max": diffs[-1] if diffs else None,
                                 ">10分": sum(1 for x in diffs if x > 10)},
        "rank_corr_old_new": _spearman([old[s]["composite_score"] for s in common],
                                       [new[s]["composite_score"] for s in common]),
        "top10pct_overlap": f"{len(top_old & top_new)} / {top_n}",
    }


def apply(conn, tag: str) -> dict:
    today = _today()
    comp_date = _comp_date(conn)
    fb, cb, mb = (f"factor_scores_refresh_bak_{tag}", f"comprehensive_fund_bak_{tag}",
                  f"factor_scores_refresh_meta_{tag}")
    if _exists(conn, fb) or _exists(conn, cb) or _exists(conn, mb):
        raise SystemExit(f"备份表 {fb} / {cb} / {mb} 已存在,拒绝写(换个 TAG 或先 --restore)")
    if not comp_date:
        raise SystemExit("comprehensive_scores 是空的,拒绝写")
    conn.execute("BEGIN IMMEDIATE")
    conn.execute(f"CREATE TABLE {fb} AS SELECT * FROM factor_scores WHERE calc_date=?", (today,))
    conn.execute(f"CREATE TABLE {cb} AS SELECT stock_id, calc_date, fundamental_score "
                 "FROM comprehensive_scores WHERE calc_date=?", (comp_date,))
    conn.execute(f"CREATE TABLE {mb} (factor_date TEXT, comp_date TEXT, created_at TEXT)")
    conn.execute(f"INSERT INTO {mb} VALUES (?, ?, datetime('now'))", (today, comp_date))
    conn.commit()
    bak_f = conn.execute(f"SELECT COUNT(*) FROM {fb}").fetchone()[0]
    bak_c = conn.execute(f"SELECT COUNT(*) FROM {cb}").fetchone()[0]

    from services.factor_engine import FactorEngine

    e = FactorEngine(conn)
    ids = e._active_stock_ids()
    t0 = time.time()
    res = e.calculate_all(ids, sync_comprehensive=False)
    secs = round(time.time() - t0, 1)
    ok = {r["stock_id"]: r["composite_score"] for r in res if "error" not in r}
    errors = [r for r in res if "error" in r]

    conn.execute("BEGIN IMMEDIATE")
    cur = conn.executemany("UPDATE comprehensive_scores SET fundamental_score=? WHERE stock_id=? AND calc_date=?",
                           [(v, sid, comp_date) for sid, v in ok.items()])
    updated = cur.rowcount
    conn.commit()
    return {"factor_scores_write_date": today, "comprehensive_date": comp_date, "backup": {fb: bak_f, cb: bak_c}, "computed": len(ok), "errors": len(errors),
            "error_sample": [str(r.get("error"))[:120] for r in errors[:3]], "seconds": secs,
            "comprehensive_updated": updated,
            "factor_scores_rows_today": conn.execute(
                "SELECT COUNT(*) FROM factor_scores WHERE calc_date=?", (today,)).fetchone()[0]}


def restore(conn, tag: str) -> dict:
    fb, cb, mb = (f"factor_scores_refresh_bak_{tag}", f"comprehensive_fund_bak_{tag}",
                  f"factor_scores_refresh_meta_{tag}")
    if not (_exists(conn, fb) and _exists(conn, cb) and _exists(conn, mb)):
        raise SystemExit(f"找不到备份表 {fb} / {cb} / {mb}")
    factor_date, day = conn.execute(f"SELECT factor_date, comp_date FROM {mb}").fetchone()
    cols = [r[1] for r in conn.execute(f"PRAGMA table_info({fb})").fetchall()]
    conn.execute("BEGIN IMMEDIATE")
    deleted = conn.execute("DELETE FROM factor_scores WHERE calc_date=?", (factor_date,)).rowcount
    conn.execute(f"INSERT INTO factor_scores ({', '.join(cols)}) SELECT {', '.join(cols)} FROM {fb}")
    back = conn.execute(f"SELECT COUNT(*) FROM {fb}").fetchone()[0]
    upd = conn.execute(
        f"""UPDATE comprehensive_scores SET fundamental_score =
              (SELECT b.fundamental_score FROM {cb} b WHERE b.stock_id = comprehensive_scores.stock_id)
            WHERE calc_date=? AND stock_id IN (SELECT stock_id FROM {cb})""", (day,)).rowcount
    conn.commit()
    return {"factor_scores_date": factor_date, "comprehensive_date": day, "factor_scores_deleted": deleted, "factor_scores_restored": back,
            "comprehensive_restored": upd, "note": f"备份表 {fb} / {cb} / {mb} 保留,确认后可手动删"}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--apply", metavar="TAG", help="备份后写库,TAG 如 20261212")
    g.add_argument("--restore", metavar="TAG", help="按备份恢复")
    a = ap.parse_args()
    if a.apply:
        conn = connect_db(write=True)
        r = apply(conn, _tag_ok(a.apply))
    elif a.restore:
        conn = connect_db(write=True)
        r = restore(conn, _tag_ok(a.restore))
    else:
        conn = connect_db(ro=True)
        r = preview(conn)
    conn.close()
    for k, v in r.items():
        print(f"{k}: {v}")


if __name__ == "__main__":
    main()
