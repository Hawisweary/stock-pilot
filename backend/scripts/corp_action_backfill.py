#!/usr/bin/env python3
"""补记模拟盘在"送转 / 分红处理启用日"之前少记的分红和送转(默认只预览;Harry 12/9 定:补)。

    cd backend && python scripts/corp_action_backfill.py                  # 预览:每笔怎么补
    cd backend && python scripts/corp_action_backfill.py --apply          # 备份后写库
    cd backend && python scripts/corp_action_backfill.py --restore 20261211   # 按备份原样恢复

少记了哪些:沿用 scripts/corp_action_history_preview.py(按成交记录还原除权前一天收盘的持股)。怎么补:
- 现金分红:持股 × 每股税前分红 → 组合现金增加,记一条 DIVIDEND(和每日处理同口径)
- 送转股,分两种(组合收益统计按成交记录 FIFO 重算持仓批次,补法要和它对得上):
  · 除权日起这只股票没卖过、除权前买的批次现在还原样持有 → 这些批次按比例加股、摊薄成本(同每日处理),记一条 BONUS
  · 除权日起卖过 → 送转股按除权日起各次卖出的成交均价折成现金,记一条 DIVIDEND(shares = 送转股数,price = 折算价)。
    不补股:那些股在真实情况下会跟着当时的卖单一起卖掉,补成现在的持股反而对不上成交记录
- 同一只股票前一次补成股的,后面的分红按补后的股数算;折成现金的不再参与后面的分红(近似,影响很小)
- 净值历史不改:补的现金在下一次快照里一次体现;成交记录日期写除权日,reason 带 corporate_action_backfill:<标签>
- 每笔写一行 portfolio_corp_actions(applied_at = backfill:<标签>),每日处理不会再处理同一笔

写库前把 portfolios / portfolio_lots / portfolio_positions / portfolio_corp_actions 整表备份到 <表名>_cab_bak_<北京日期>
(已存在就拒绝),一个短事务写完。--restore 用备份表换回这四张表,并删掉这次插入的成交记录。
"""
from __future__ import annotations

import argparse
import json
import math
import sqlite3
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import config  # noqa: E402
from scripts.corp_action_history_preview import find_missed, start_date  # noqa: E402

TABLES = ("portfolios", "portfolio_lots", "portfolio_positions", "portfolio_corp_actions")
REASON = "corporate_action_backfill"


def _latest_close(conn, sid: int) -> float | None:
    row = conn.execute("SELECT close FROM stock_daily_quotes WHERE stock_id=? AND close > 0 "
                       "ORDER BY trade_date DESC LIMIT 1", (sid,)).fetchone()
    return float(row[0]) if row else None


def plan(conn, until: str) -> list[dict]:
    """→ 每笔除权一项:held、cash(现金分红)、bonus(送转股数)、route(shares / cash / none)、加股明细或折算价。"""
    items = sorted(find_missed(conn, until), key=lambda i: (i["ex_date"], i["portfolio_id"], i["stock_id"]))
    try:
        done = {(p, s, d) for p, s, d in conn.execute("SELECT portfolio_id, stock_id, ex_date FROM portfolio_corp_actions")}
    except sqlite3.OperationalError:  # 每日处理还没跑过(表还没建)
        done = set()
    extra: dict[tuple, int] = defaultdict(int)   # 前面补成股的,后面分红按补后股数
    out = []
    for it in items:
        pid, sid, ex = it["portfolio_id"], it["stock_id"], it["ex_date"]
        if (pid, sid, ex) in done:
            continue
        cash_div, bo, co = conn.execute(
            "SELECT cash_div, bonus_ratio, transfer_ratio FROM stock_ex_rights WHERE stock_id=? AND ex_date=?",
            (sid, ex)).fetchone()
        ratio = (float(bo or 0) + float(co or 0)) / 10.0
        held = it["held"] + extra[(pid, sid)]
        p = {"portfolio_id": pid, "stock_id": sid, "code": it["code"], "name": it["name"], "ex_date": ex,
             "held": held, "cash_per_share": float(cash_div or 0), "ratio": ratio,
             "cash": round(held * float(cash_div or 0), 2), "bonus": math.floor(held * ratio + 1e-9) if ratio > 0 else 0,
             "route": "none", "lot_adds": [], "comp_price": None, "comp_cash": 0.0}
        if p["bonus"] > 0:
            sells = conn.execute(
                """SELECT shares, price FROM trade_journal WHERE portfolio_id=? AND stock_id=? AND action='SELL'
                   AND trade_date >= ?""", (pid, sid, ex)).fetchall()
            lots = conn.execute(
                """SELECT id, shares, avg_cost FROM portfolio_lots WHERE portfolio_id=? AND stock_id=? AND shares > 0
                   AND buy_date < ? ORDER BY buy_date, id""", (pid, sid, ex)).fetchall()
            if not sells and sum(int(s) for _, s, _ in lots) == held:
                p["route"] = "shares"
                for lot_id, sh, cost in lots:
                    add = math.floor(int(sh) * ratio + 1e-9)
                    if add > 0:
                        p["lot_adds"].append([lot_id, int(sh), add, round(float(cost) * int(sh) / (int(sh) + add), 4)])
                p["bonus"] = sum(a for _, _, a, _ in p["lot_adds"])     # 按批次取整,同每日处理
                extra[(pid, sid)] += p["bonus"]
            else:
                p["route"] = "cash"
                tot = sum(int(s or 0) for s, _ in sells)
                price = (sum(int(s or 0) * float(px or 0) for s, px in sells) / tot) if tot else _latest_close(conn, sid)
                p["comp_price"] = round(price, 4) if price else None
                p["comp_cash"] = round(p["bonus"] * price, 2) if price else 0.0
        if p["cash"] > 0 or p["bonus"] > 0:
            out.append(p)
    return out


def apply(db_path: str, items: list[dict], *, tag: str | None = None) -> dict:
    from services.portfolio_svc import _sync_positions_from_lots

    tag = tag or datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y%m%d")
    reason = f"{REASON}:{tag}"
    conn = sqlite3.connect(db_path, timeout=60)
    try:
        conn.execute("PRAGMA busy_timeout=60000")
        from services.corporate_actions import ensure_tables

        ensure_tables(conn)
        conn.commit()
        for t in TABLES:
            if conn.execute("SELECT 1 FROM sqlite_master WHERE name=?", (f"{t}_cab_bak_{tag}",)).fetchone():
                raise SystemExit(f"备份表 {t}_cab_bak_{tag} 已存在,未写库,停下")
        if any(it["route"] == "cash" and it["bonus"] > 0 and not it["comp_price"] for it in items):
            raise SystemExit("有送转股找不到折算价,未写库,停下")
        now = f"backfill:{tag}"
        conn.execute("BEGIN IMMEDIATE")
        for t in TABLES:
            conn.execute(f"CREATE TABLE {t}_cab_bak_{tag} AS SELECT * FROM {t}")
        touched, cash_by_pid = set(), defaultdict(float)
        n_journal = 0
        for it in items:
            pid, sid = it["portfolio_id"], it["stock_id"]
            if it["cash"] > 0:
                conn.execute(
                    """INSERT INTO trade_journal (portfolio_id, stock_id, action, shares, price, trade_date, code, name,
                                                  commission, tax, cash_delta, reason)
                       VALUES (?,?, 'DIVIDEND', ?, ?, ?, ?, ?, 0, 0, ?, ?)""",
                    (pid, sid, it["held"], it["cash_per_share"], it["ex_date"], it["code"], it["name"], it["cash"], reason))
                cash_by_pid[pid] += it["cash"]
                n_journal += 1
            if it["route"] == "shares" and it["bonus"] > 0:
                for lot_id, _old, add, new_cost in it["lot_adds"]:
                    conn.execute("UPDATE portfolio_lots SET shares = shares + ?, avg_cost=? WHERE id=?",
                                 (add, new_cost, lot_id))
                conn.execute(
                    """INSERT INTO trade_journal (portfolio_id, stock_id, action, shares, price, trade_date, code, name,
                                                  commission, tax, cash_delta, reason)
                       VALUES (?,?, 'BONUS', ?, ?, ?, ?, ?, 0, 0, 0, ?)""",
                    (pid, sid, it["bonus"], it["ratio"], it["ex_date"], it["code"], it["name"], reason))
                touched.add(pid)
                n_journal += 1
            elif it["route"] == "cash" and it["comp_cash"] > 0:
                conn.execute(
                    """INSERT INTO trade_journal (portfolio_id, stock_id, action, shares, price, trade_date, code, name,
                                                  commission, tax, cash_delta, reason)
                       VALUES (?,?, 'DIVIDEND', ?, ?, ?, ?, ?, 0, 0, ?, ?)""",
                    (pid, sid, it["bonus"], it["comp_price"], it["ex_date"], it["code"], it["name"], it["comp_cash"],
                     reason + ":送转折现"))
                cash_by_pid[pid] += it["comp_cash"]
                n_journal += 1
            conn.execute(
                """INSERT INTO portfolio_corp_actions (portfolio_id, stock_id, ex_date, shares_before, shares_added, cash,
                                                       applied_at) VALUES (?,?,?,?,?,?,?)""",
                (pid, sid, it["ex_date"], it["held"], it["bonus"] if it["route"] == "shares" else 0,
                 round(it["cash"] + it["comp_cash"], 2), now))
        for pid, c in cash_by_pid.items():
            conn.execute("UPDATE portfolios SET cash = cash + ? WHERE id=?", (round(c, 2), pid))
        for pid in touched:
            _sync_positions_from_lots(conn, pid)
        conn.commit()
        return {"tag": tag, "backup_tables": [f"{t}_cab_bak_{tag}" for t in TABLES], "events": len(items),
                "journal_rows": n_journal, "cash_added": {str(k): round(v, 2) for k, v in sorted(cash_by_pid.items())},
                "cash_total": round(sum(cash_by_pid.values()), 2), "shares_added_portfolios": sorted(touched)}
    except BaseException:
        if conn.in_transaction:
            conn.rollback()
        raise
    finally:
        conn.close()


def restore(db_path: str, tag: str) -> dict:
    conn = sqlite3.connect(db_path, timeout=60)
    try:
        conn.execute("PRAGMA busy_timeout=60000")
        for t in TABLES:
            if not conn.execute("SELECT 1 FROM sqlite_master WHERE name=?", (f"{t}_cab_bak_{tag}",)).fetchone():
                raise SystemExit(f"没有备份表 {t}_cab_bak_{tag}")
        conn.execute("BEGIN IMMEDIATE")
        rows = {}
        for t in TABLES:
            conn.execute(f"DELETE FROM {t}")
            rows[t] = conn.execute(f"INSERT INTO {t} SELECT * FROM {t}_cab_bak_{tag}").rowcount
        j = conn.execute("DELETE FROM trade_journal WHERE reason LIKE ?", (f"{REASON}:{tag}%",)).rowcount
        conn.commit()
        return {"restored": rows, "journal_deleted": j}
    except BaseException:
        if conn.in_transaction:
            conn.rollback()
        raise
    finally:
        conn.close()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--db", default=config.DB_PATH)
    ap.add_argument("--until", default=None, help="默认 corp_action_meta 里的启用日")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--restore", default=None)
    a = ap.parse_args(argv)
    if a.restore:
        print(json.dumps(restore(a.db, a.restore), ensure_ascii=False))
        return 0
    conn = sqlite3.connect(f"file:{a.db}?mode=ro", uri=True, timeout=30)
    try:
        until = a.until or start_date(conn)
        if not until:
            print("没有启用日(corp_action_meta.start_date),停下")
            return 1
        items = plan(conn, until)
    finally:
        conn.close()
    for it in items:
        print(json.dumps({k: it[k] for k in ("portfolio_id", "code", "ex_date", "held", "cash", "bonus", "route",
                                             "comp_price", "comp_cash")}, ensure_ascii=False))
    by = defaultdict(float)
    for it in items:
        by[it["portfolio_id"]] += it["cash"] + it["comp_cash"]
    print(json.dumps({"启用日": until, "笔数": len(items), "组合数": len(by),
                      "现金分红": round(sum(i["cash"] for i in items), 2),
                      "送转补股": sum(i["bonus"] for i in items if i["route"] == "shares"),
                      "送转折现": round(sum(i["comp_cash"] for i in items), 2),
                      "各组合加现金": {str(k): round(v, 2) for k, v in sorted(by.items())}}, ensure_ascii=False))
    if not a.apply:
        print("预览:未写库(加 --apply 才写)")
        return 0
    print(json.dumps(apply(a.db, items), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
