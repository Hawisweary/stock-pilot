#!/usr/bin/env python3
"""只读:模拟盘在"送转 / 分红处理启用日"之前少算了多少。

`services/corporate_actions.py`(2026-12-04 上线)从启用日起每天处理除权除息,按设计不追溯更早的。
这里按成交记录还原每个组合在每次除权前一天收盘的持股(买入成交日 < 除权日,减去卖出成交日 < 除权日),
算出启用日之前每次除权少记的:
- 现金分红 = 持股 × 每股税前分红
- 送转股 = floor(持股 × (送 + 转) / 10),价值按除权日收盘价估(ArcticDB 原始价,没有就用 SQLite)
并标出这只股票现在是否还持有(补的时候处理方式不同:还持有可以补股,卖掉了只能补现金)。

不写库。补不补、怎么补由 Harry 定。

用法:
  cd backend && python scripts/corp_action_history_preview.py [--until 2026-12-04] [--report x.json]
"""
from __future__ import annotations

import argparse
import json
import math
import sqlite3
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import config  # noqa: E402


def start_date(conn) -> str | None:
    try:
        row = conn.execute("SELECT value FROM corp_action_meta WHERE key='start_date'").fetchone()
    except sqlite3.OperationalError:
        return None
    return row[0] if row and row[0] else None


def holdings_before(trades: list[tuple], ex_date: str) -> int:
    """trades: [(trade_date, action, shares)];除权日前一天收盘的持股。"""
    n = 0
    for d, act, sh in trades:
        if str(d)[:10] >= ex_date:
            break
        if act == "BUY":
            n += int(sh or 0)
        elif act == "SELL":
            n -= int(sh or 0)
        elif act == "BONUS":
            n += int(sh or 0)
    return max(n, 0)


def find_missed(conn, until: str) -> list[dict]:
    trades: dict[tuple, list] = defaultdict(list)
    for pid, sid, d, act, sh in conn.execute(
        """SELECT portfolio_id, stock_id, trade_date, action, shares FROM trade_journal
           WHERE action IN ('BUY','SELL','BONUS') AND stock_id IS NOT NULL ORDER BY trade_date, id"""):
        trades[(pid, sid)].append((d, act, sh))
    if not trades:
        return []
    first = min(t[0][0] for t in trades.values())
    by_stock: dict[int, list] = defaultdict(list)
    for pid, sid in trades:
        by_stock[sid].append(pid)
    out = []
    for sid, ex_date, cash_div, bo, co, code, name in conn.execute(
        """SELECT e.stock_id, e.ex_date, e.cash_div, e.bonus_ratio, e.transfer_ratio, s.code, s.name
           FROM stock_ex_rights e JOIN stocks s ON s.id = e.stock_id
           WHERE e.ex_date > ? AND e.ex_date < ? ORDER BY e.ex_date""", (str(first)[:10], until)):
        if sid not in by_stock:
            continue
        ratio = (float(bo or 0) + float(co or 0)) / 10.0
        cash_ps = float(cash_div or 0)
        if ratio <= 0 and cash_ps <= 0:
            continue
        for pid in by_stock[sid]:
            held = holdings_before(trades[(pid, sid)], ex_date)
            if held <= 0:
                continue
            out.append({"portfolio_id": pid, "stock_id": sid, "code": code, "name": name, "ex_date": ex_date,
                        "held": held, "cash": round(held * cash_ps, 2),
                        "bonus_shares": math.floor(held * ratio + 1e-9) if ratio > 0 else 0})
    return out


def _closes(conn, items: list[dict]) -> dict[tuple, float]:
    """(code, ex_date) → 除权日收盘(原始价)。先 ArcticDB,缺的用 SQLite。"""
    need = {(it["code"], it["ex_date"]) for it in items if it["bonus_shares"] > 0}
    px: dict[tuple, float] = {}
    if not need:
        return px
    try:
        import pandas as pd

        from services import arctic_store as st

        lib = st.get_library(st.LIB_CN, create=False)
        dates = sorted({d for _, d in need})
        df = st.read_daily(dates[0], dates[-1], codes=sorted({c for c, _ in need}), columns=["close"], lib=lib)
        for (td, ts), v in df["close"].items():
            k = (str(ts)[:6], pd.Timestamp(td).strftime("%Y-%m-%d"))
            if k in need and v == v:
                px[k] = float(v)
    except Exception:
        pass
    for code, d in need - set(px):
        row = conn.execute(
            """SELECT q.close FROM stock_daily_quotes q JOIN stocks s ON s.id=q.stock_id
               WHERE s.code=? AND q.trade_date=?""", (code, d)).fetchone()
        if row and row[0]:
            px[(code, d)] = float(row[0])
    return px


def summarize(conn, items: list[dict]) -> dict:
    px = _closes(conn, items)
    held_now = {(pid, sid) for pid, sid in conn.execute(
        "SELECT DISTINCT portfolio_id, stock_id FROM portfolio_lots WHERE shares > 0")}
    names = dict(conn.execute("SELECT id, name FROM portfolios").fetchall())
    init = dict(conn.execute("SELECT id, initial_cash FROM portfolios").fetchall())
    per: dict[int, dict] = {}
    for it in items:
        p = it.get("close_on_ex") or px.get((it["code"], it["ex_date"]))
        it["bonus_value_est"] = round(it["bonus_shares"] * p, 2) if (it["bonus_shares"] and p) else (
            0.0 if not it["bonus_shares"] else None)
        it["still_held"] = (it["portfolio_id"], it["stock_id"]) in held_now
        s = per.setdefault(it["portfolio_id"], {"portfolio": names.get(it["portfolio_id"]), "events": 0,
                                                "cash": 0.0, "bonus_value_est": 0.0, "bonus_no_price": 0})
        s["events"] += 1
        s["cash"] = round(s["cash"] + it["cash"], 2)
        if it["bonus_value_est"] is None:
            s["bonus_no_price"] += 1
        else:
            s["bonus_value_est"] = round(s["bonus_value_est"] + it["bonus_value_est"], 2)
    for pid, s in per.items():
        s["total_est"] = round(s["cash"] + s["bonus_value_est"], 2)
        ic = init.get(pid) or 0
        s["pct_of_initial"] = round(s["total_est"] / ic * 100, 2) if ic else None
    return {"portfolios": dict(sorted(per.items())), "items": items}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--db", default=config.DB_PATH)
    ap.add_argument("--until", default=None, help="默认用 corp_action_meta 里的启用日;没有就用今天")
    ap.add_argument("--report", default=None)
    args = ap.parse_args(argv)
    conn = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True, timeout=30)
    try:
        from datetime import date

        until = args.until or start_date(conn) or date.today().isoformat()
        items = find_missed(conn, until)
        r = summarize(conn, items)
    finally:
        conn.close()
    r["until"] = until
    print(json.dumps({"启用日(之前的算少记)": until, "涉及组合": len(r["portfolios"]), "除权次数": len(items),
                      "少记现金分红": round(sum(i["cash"] for i in items), 2),
                      "少记送转股价值(估)": round(sum(i["bonus_value_est"] or 0 for i in items), 2)},
                     ensure_ascii=False))
    for pid, s in r["portfolios"].items():
        print(f"[组合 {pid}] " + json.dumps(s, ensure_ascii=False))
    if args.report:
        with open(args.report, "w", encoding="utf-8") as fh:
            json.dump(r, fh, ensure_ascii=False, indent=2)
    print("只读:未写库")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
