"""模拟盘送转 / 分红(2026-12-04)。

以前模拟盘完全不处理除权除息:除权后持仓股数和成本不变、现金分红不入账,原始价估值在除权日显示一笔假亏损。

数据:每天用 Tushare `dividend(ex_date=…)` 拉最近 / 未来几天已实施的方案,写进现有的 `stock_ex_rights`
(单位沿用它的:送股、转增按每 10 股,现金按每股税前;source='tushare')。以前这张表只在新增股票时同步一次。

应用(除权日开盘、执行待成交单之前;每日任务里再补一次):对"除权前一天收盘时还持有"的分批持仓
(buy_date < ex_date):
- 送转:每批股数 += floor(股数 × (送 + 转) / 10),总成本不变(成本价按比例摊薄)
- 现金分红:按税前每股分红 × 除权前股数记入组合现金(简化:除权日入账、不扣红利税 —— 实际红利税按持有期在卖出时扣)
- 每次处理记成交记录(DIVIDEND / BONUS),并登记 portfolio_corp_actions,不会重复处理
- 送转时这只股票还没执行、执行日 ≥ 除权日的待成交单,股数同比例放大(否则海龟出场等"全部卖出"会剩下送的股)
- 只处理"启用日"之后的除权:第一次运行时把当天记为启用日,之前的历史除权不追溯(否则会一次性补进多年分红)
"""
from __future__ import annotations

import math
import sqlite3
from datetime import datetime
from typing import Iterable
from zoneinfo import ZoneInfo

CN = ZoneInfo("Asia/Shanghai")


def ensure_tables(conn: sqlite3.Connection) -> None:
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS portfolio_corp_actions (
            portfolio_id INTEGER NOT NULL, stock_id INTEGER NOT NULL, ex_date TEXT NOT NULL,
            shares_before INTEGER, shares_added INTEGER, cash REAL, applied_at TEXT,
            PRIMARY KEY (portfolio_id, stock_id, ex_date)
        );
        CREATE TABLE IF NOT EXISTS corp_action_meta (key TEXT PRIMARY KEY, value TEXT);
    """)
    from services.adjust_factor_sync import ensure_ex_rights_table

    ensure_ex_rights_table(conn)


def bonus_ratio_per_share(bonus_per10: float | None, transfer_per10: float | None) -> float:
    return (float(bonus_per10 or 0) + float(transfer_per10 or 0)) / 10.0


def scale_fifo_lots(lots: list[dict], ratio: float) -> None:
    """FIFO 统计里的持仓批次遇送转:每批股数 += floor(股数 × ratio),成本价按比例摊薄(总成本不变)。"""
    if ratio <= 0:
        return
    for lot in lots:
        old = int(lot.get("shares") or 0)
        add = math.floor(old * ratio + 1e-9)
        if old > 0 and add > 0:
            lot["price"] = float(lot["price"]) * old / (old + add)
            lot["shares"] = old + add


# ── 数据 ────────────────────────────────────────────────────────────────


def sync_dividends(conn: sqlite3.Connection, pro, days: Iterable[str]) -> dict:
    """Tushare dividend(ex_date) → stock_ex_rights(只要 div_proc='实施')。days 为 'YYYY-MM-DD'。"""
    ensure_tables(conn)
    ids = {str(c): int(i) for c, i in conn.execute("SELECT code, id FROM stocks").fetchall() if c}
    n, unknown, calls = 0, 0, 0
    for d in days:
        ds = d if "-" in d else f"{d[:4]}-{d[4:6]}-{d[6:8]}"
        df = pro.dividend(ex_date=ds.replace("-", ""))
        calls += 1
        if df is None or df.empty:
            continue
        if "div_proc" in df.columns:
            df = df[df["div_proc"] == "实施"]
        for r in df.to_dict("records"):
            sid = ids.get(str(r.get("ts_code") or "")[:6])
            if sid is None:
                unknown += 1
                continue
            stk = float(r.get("stk_div") or 0)
            bo = r.get("stk_bo_rate")
            co = r.get("stk_co_rate")
            bo = float(bo) * 10 if bo == bo and bo is not None else None
            co = float(co) * 10 if co == co and co is not None else None
            if bo is None and co is None:
                bo, co = stk * 10, 0.0
            cash = r.get("cash_div_tax")
            cash = float(cash) if cash == cash and cash is not None else 0.0
            conn.execute(
                """INSERT INTO stock_ex_rights (stock_id, ex_date, cash_div, bonus_ratio, transfer_ratio, plan_notice_date, source)
                   VALUES (?,?,?,?,?,?, 'tushare')
                   ON CONFLICT(stock_id, ex_date) DO UPDATE SET cash_div=excluded.cash_div,
                     bonus_ratio=excluded.bonus_ratio, transfer_ratio=excluded.transfer_ratio, source='tushare'""",
                (sid, ds, cash, bo or 0.0, co or 0.0,
                 str(r.get("ann_date") or "")),
            )
            n += 1
    conn.commit()
    return {"calls": calls, "events": n, "unknown_stock": unknown}


# ── 应用到模拟盘 ────────────────────────────────────────────────────────


def _start_date(conn: sqlite3.Connection, as_of: str) -> str:
    row = conn.execute("SELECT value FROM corp_action_meta WHERE key='start_date'").fetchone()
    if row and row[0]:
        return row[0]
    conn.execute("INSERT OR REPLACE INTO corp_action_meta (key, value) VALUES ('start_date', ?)", (as_of,))
    return as_of


def apply_corporate_actions(conn: sqlite3.Connection, as_of: str) -> dict:
    """把 ex_date ∈ [启用日, as_of] 的送转 / 分红应用到所有组合,返回处理摘要。调用方负责 commit。"""
    from services.portfolio_svc import _sync_positions_from_lots

    ensure_tables(conn)
    start = _start_date(conn, as_of)
    events = conn.execute(
        """SELECT e.stock_id, e.ex_date, e.cash_div, e.bonus_ratio, e.transfer_ratio, s.code, s.name
           FROM stock_ex_rights e JOIN stocks s ON s.id = e.stock_id
           WHERE e.ex_date >= ? AND e.ex_date <= ? ORDER BY e.ex_date""",
        (start, as_of),
    ).fetchall()
    now = datetime.now(CN).isoformat(timespec="seconds")
    touched: set[int] = set()
    applied = []
    for sid, ex_date, cash_div, bo, co, code, name in events:
        ratio = bonus_ratio_per_share(bo, co)
        cash_ps = float(cash_div or 0)
        if ratio <= 0 and cash_ps <= 0:
            continue
        pids = [r[0] for r in conn.execute(
            """SELECT DISTINCT portfolio_id FROM portfolio_lots
               WHERE stock_id=? AND shares > 0 AND buy_date < ?""", (sid, ex_date)).fetchall()]
        for pid in pids:
            if conn.execute("SELECT 1 FROM portfolio_corp_actions WHERE portfolio_id=? AND stock_id=? AND ex_date=?",
                            (pid, sid, ex_date)).fetchone():
                continue
            lots = conn.execute(
                """SELECT id, shares, avg_cost FROM portfolio_lots
                   WHERE portfolio_id=? AND stock_id=? AND shares > 0 AND buy_date < ? ORDER BY buy_date, id""",
                (pid, sid, ex_date)).fetchall()
            before = sum(int(s) for _, s, _ in lots)
            added = 0
            for lot_id, shares, avg_cost in lots:
                add = math.floor(int(shares) * ratio + 1e-9) if ratio > 0 else 0
                if add > 0:
                    new = int(shares) + add
                    conn.execute("UPDATE portfolio_lots SET shares=?, avg_cost=? WHERE id=?",
                                 (new, round(float(avg_cost) * int(shares) / new, 4), lot_id))
                    added += add
            cash = round(before * cash_ps, 2)
            if cash > 0:
                conn.execute("UPDATE portfolios SET cash = cash + ? WHERE id=?", (cash, pid))
                conn.execute(
                    """INSERT INTO trade_journal (portfolio_id, stock_id, action, shares, price, trade_date, code, name,
                                                  commission, tax, cash_delta, reason)
                       VALUES (?,?, 'DIVIDEND', ?, ?, ?, ?, ?, 0, 0, ?, 'corporate_action')""",
                    (pid, sid, before, cash_ps, ex_date, code, name, cash))
            if added > 0:
                conn.execute(
                    """INSERT INTO trade_journal (portfolio_id, stock_id, action, shares, price, trade_date, code, name,
                                                  commission, tax, cash_delta, reason)
                       VALUES (?,?, 'BONUS', ?, ?, ?, ?, ?, 0, 0, 0, 'corporate_action')""",
                    (pid, sid, added, ratio, ex_date, code, name))
            if ratio > 0:  # 还没执行的单按同比例放大股数,保持"全部卖出 / 买入金额不变"的意图
                conn.execute(
                    """UPDATE portfolio_pending_orders
                       SET shares = shares + CAST(shares * ? + 1e-9 AS INTEGER)
                       WHERE portfolio_id=? AND code=? AND status='pending' AND execute_date >= ?
                         AND shares IS NOT NULL AND shares > 0""",
                    (ratio, pid, code, ex_date))
            conn.execute(
                """INSERT INTO portfolio_corp_actions (portfolio_id, stock_id, ex_date, shares_before, shares_added, cash, applied_at)
                   VALUES (?,?,?,?,?,?,?)""", (pid, sid, ex_date, before, added, cash, now))
            touched.add(pid)
            applied.append({"portfolio_id": pid, "code": code, "ex_date": ex_date,
                            "shares_before": before, "shares_added": added, "cash": cash})
    for pid in touched:
        _sync_positions_from_lots(conn, pid)
    return {"start_date": start, "events": len(events), "applied": applied}


# ── 调度入口 ────────────────────────────────────────────────────────────


def _window_days(as_of: str, back: int = 5, forward: int = 7) -> list[str]:
    """as_of 往前 back 个、往后 forward 个交易日(含 as_of 若为交易日),'YYYY-MM-DD'。"""
    from datetime import date, timedelta

    from services.trade_calendar import is_trading_day

    d0 = date.fromisoformat(as_of[:10])
    out, cur, n = [], d0, 0
    while n < back:
        cur -= timedelta(days=1)
        if is_trading_day(cur):
            out.append(cur.isoformat())
            n += 1
        if (d0 - cur).days > 40:
            break
    out.reverse()
    if is_trading_day(d0):
        out.append(d0.isoformat())
    cur, n = d0, 0
    while n < forward:
        cur += timedelta(days=1)
        if is_trading_day(cur):
            out.append(cur.isoformat())
            n += 1
        if (cur - d0).days > 40:
            break
    return out


def _summary(r: dict) -> str:
    a = r.get("applied") or []
    if not a:
        return "无"
    cash = round(sum(x["cash"] for x in a), 2)
    added = sum(x["shares_added"] for x in a)
    return f"{len(a)} 笔,分红 ¥{cash},送转 {added} 股"


def run_daily(as_of: str) -> str:
    """每日任务:同步除权日在 as_of 前 5 / 后 7 个交易日的已实施方案(约 13 次 Tushare 请求),再补处理到 as_of。"""
    from db_util import connect_db
    from services.tushare_adapter import _pro

    conn = connect_db(write=True)
    try:
        s = sync_dividends(conn, _pro(), _window_days(as_of))
        r = apply_corporate_actions(conn, as_of)
        conn.commit()
    finally:
        conn.close()
    return f"同步 {s['events']} 条 · 处理 {_summary(r)}"


def run_morning(as_of: str | None = None) -> str:
    """开盘任务:执行待成交单之前,处理到今天为止的除权(不联网)。非交易日返回空串。"""
    from datetime import date

    from db_util import connect_db
    from services.trade_calendar import is_trading_day

    d = date.fromisoformat(as_of) if as_of else datetime.now(CN).date()
    if not is_trading_day(d):
        return ""
    conn = connect_db(write=True)
    try:
        r = apply_corporate_actions(conn, d.isoformat())
        conn.commit()
    finally:
        conn.close()
    return _summary(r)
