"""概览页一次要的东西:组合平均走势、各组合下次调仓、行情新不新、有没有卡住的单子。全部只读。"""
from __future__ import annotations

from datetime import date, timedelta

from db_util import connect_db

# 自动调仓的间隔(交易日),和 portfolio_svc.queue_scheduled_rebalances 一致
_REBALANCE_EVERY = {"weekly": 5, "monthly": 20}


def average_curve(snaps: list[tuple[int, str, float]]) -> list[dict]:
    """所有组合等权平均的累计收益(%)。

    - 组合不是同一天建的,直接平均各自的累计收益会被新组合拉平。所以先算每个组合这一段的涨跌,取平均再连乘。
    - 从一半以上组合已经建立那天起算,不让最早一两个组合的涨跌代表全体。
    - 有些日子只有少数组合记了净值:不到已建立组合的一半就跳过这天,下一个完整的日子一起算进去;
      其余日子里个别没记的按没动算。
    """
    by_date: dict[str, dict[int, float]] = {}
    for pid, d, v in snaps:
        if v and v > 0:
            by_date.setdefault(d, {})[pid] = float(v)
    total = len({pid for vals in by_date.values() for pid in vals})
    out: list[dict] = []
    last: dict[int, float] = {}
    level = 1.0
    for d in sorted(by_date):
        vals = by_date[d]
        known = last.keys() | vals.keys()
        if len(vals) * 2 < len(known):
            continue
        if len(known) * 2 >= total:
            if out:
                level *= 1 + sum(vals.get(pid, v) / v - 1 for pid, v in last.items()) / len(last)
            out.append({"date": d, "ret_pct": round((level - 1) * 100, 2), "n": len(known)})
        last.update(vals)
    return out


def next_rebalance(schedule: str | None, last: str | None, today: date) -> dict | None:
    """下次自动调仓的信号日和还差几个交易日;没开自动调仓返回 None。"""
    from services.trade_calendar import is_trading_day, next_trading_day

    every = _REBALANCE_EVERY.get(schedule or "")
    if not every:
        return None
    if not last:
        return {"days_left": 0, "date": today.isoformat()}
    cur, n = date.fromisoformat(last[:10]), 0
    while n < every:
        cur = next_trading_day(cur)
        n += 1
    if cur <= today:
        cur = today if is_trading_day(today) else next_trading_day(today)
        return {"days_left": 0, "date": cur.isoformat()}
    left, d = 0, today
    while d < cur:
        d = next_trading_day(d)
        left += 1
    return {"days_left": left, "date": cur.isoformat()}


def _trading_days_behind(latest: str | None, today: date) -> int | None:
    """最新行情落后几个交易日。当天的行情要收盘后才有,所以只数到昨天。"""
    from services.trade_calendar import is_trading_day

    if not latest:
        return None
    d, n = date.fromisoformat(latest[:10]), 0
    while d + timedelta(days=1) < today:
        d += timedelta(days=1)
        n += 1 if is_trading_day(d) else 0
    return n


def get_home_overview(today: date | None = None) -> dict:
    from services.portfolio_svc import stale_pending_orders

    today = today or date.today()
    conn = connect_db(ro=True)
    try:
        snaps = [tuple(r) for r in conn.execute(
            "SELECT portfolio_id, snapshot_date, total_value FROM portfolio_snapshots "
            "WHERE portfolio_id IN (SELECT id FROM portfolios)")]
        pfs = conn.execute(
            "SELECT id, name, rebalance_schedule, last_rebalance_date, skip_next_rebalance, default_strategy "
            "FROM portfolios ORDER BY id").fetchall()
        latest = conn.execute("SELECT MAX(trade_date) FROM stock_daily_quotes").fetchone()[0]
    finally:
        conn.close()
    plans = []
    for p in pfs:
        if p["default_strategy"] == "turtle":  # 海龟按出场信号走,不在定期调仓里
            continue
        nxt = next_rebalance(p["rebalance_schedule"], p["last_rebalance_date"], today)
        if nxt:
            plans.append({"id": p["id"], "name": p["name"], "skip": bool(p["skip_next_rebalance"]), **nxt})
    plans.sort(key=lambda x: (x["date"], x["id"]))
    return {
        "today": today.isoformat(),
        "quotes": {"latest": latest, "days_behind": _trading_days_behind(latest, today)},
        "curve": average_curve(snaps),
        "rebalances": plans,
        "stuck_orders": stale_pending_orders()["stale_count"],
    }
