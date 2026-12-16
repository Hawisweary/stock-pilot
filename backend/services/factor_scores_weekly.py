"""基本面评分(factor_scores)每周全市场重算一次,由每日任务调用。

7/12 提交 9d669c5 下线旧调度循环时,"周一 09:00 每周评分重算"一起没了,评分停在年中近半年,
12/11 用 scripts/factor_scores_refresh.py 手动补了一次。这里把每周重算接回每日流水线:
- 每个自然周(周一起)的第一个交易日算一次;当天没跑成(行情不全、批量回填占用、报错),下一个交易日自动补。
- "本周算过没有"直接看 factor_scores 里本周有没有一天写满半数以上在册股票,不另存状态;
  手动重算过的那周不会再算,单只股票的零星写入不算数。
- 放在"技术面 / 因子"之前:当天的 F002 就能用上新分。当天评分行还没建,之后由"维度同步"补上;
  已经有的行(重跑时)直接 UPDATE —— 维度同步不覆盖新鲜来源的已有值。
"""
from __future__ import annotations

from datetime import date, timedelta

from db_util import connect_db


def last_full_date(conn, since: str, min_share: float = 0.5) -> str | None:
    """since(含)之后,最近一个写了半数以上在册股票的 calc_date。"""
    active = conn.execute("SELECT COUNT(*) FROM stocks WHERE is_active=1").fetchone()[0]
    row = conn.execute(
        "SELECT calc_date FROM factor_scores WHERE calc_date >= ? GROUP BY calc_date "
        "HAVING COUNT(*) >= ? ORDER BY calc_date DESC LIMIT 1",
        (since, max(1, active * min_share)),
    ).fetchone()
    return row[0] if row else None


def refresh_if_due(comp_date: str, *, quotes_ok: bool = True, today: date | None = None) -> str:
    """到期就重算并返回摘要;不到期返回空串。comp_date = 当天每日任务写评分用的日期。"""
    from services.batch_score_guard import can_run_sync
    from services.trade_calendar import is_trading_day

    today = today or date.today()
    if not is_trading_day(today):
        return ""
    monday = (today - timedelta(days=today.weekday())).isoformat()
    conn = connect_db(write=True)
    try:
        if last_full_date(conn, monday):
            return ""
        if not quotes_ok:
            return "本周未算,当日行情不全,下一交易日补"
        ok, reason = can_run_sync()
        if not ok:
            return f"本周未算,{reason},下一交易日补"

        from services.factor_engine import FactorEngine

        engine = FactorEngine(conn)
        res = engine.calculate_all(engine._active_stock_ids(), sync_comprehensive=False)
        new = {r["stock_id"]: r["composite_score"] for r in res if "error" not in r}
        upd = conn.executemany(
            "UPDATE comprehensive_scores SET fundamental_score=? WHERE stock_id=? AND calc_date=?",
            [(v, sid, comp_date) for sid, v in new.items()],
        ).rowcount
        conn.commit()
        errors = len(res) - len(new)
        return f"{len(new)}股{f',失败{errors}' if errors else ''}{f',改当日评分{upd}' if upd > 0 else ''}"
    finally:
        conn.close()
