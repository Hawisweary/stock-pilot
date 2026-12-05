"""P15 第一批:周度任务分步日志与顺序、Tushare 子项日志、动量/海龟卖单去重与孤儿单作废。"""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


# ── 周度任务 ────────────────────────────────────────────────────────────────


@pytest.fixture()
def weekly(monkeypatch):
    import services.v5_data_sync as vds

    calls: list[str] = []

    def fake_main(**kw):
        calls.append("main")
        assert kw["mode"] == "weekly" and kw["log"] is not None
        return {"steps": {"v5_scores": {"count": 1}}, "ok": True}

    def fake_script(name, timeout, pick="first"):
        calls.append(name)
        return f"{name} ok"

    import services.lhb_sync as lhb

    monkeypatch.setattr(lhb, "sync_lhb_recent_days", lambda days: calls.append("lhb") or {"days_with_data": 3})
    monkeypatch.setattr(lhb, "sync_lhb_watchlist", lambda *a, **k: pytest.fail("周度不应再逐只拉龙虎榜"))
    monkeypatch.setattr(vds, "sync_v5_data_sources", fake_main)
    monkeypatch.setattr(vds, "_run_backend_script", fake_script)
    monkeypatch.setattr(vds, "_astock_health", lambda: calls.append("health") or "全部正常")
    return vds, calls, monkeypatch


def test_weekly_light_steps_run_before_slow_main(weekly):
    vds, calls, _ = weekly
    lines: list[str] = []
    r = vds.sync_v5_weekly(log=lines.append)
    assert calls == [
        "lhb", "etf_build_pool.py", "etf_flow_calc.py", "etf_valuation_calc.py", "etf_scoring.py",
        "health", "main",
    ]
    assert r["ok"] is True
    assert set(r["weekly_extra"]) == {"lhb_recent", "etf_pool", "etf_flow", "etf_valuation", "etf_score", "astock_health"}
    assert any(ln.startswith("✓ etf_score") for ln in lines)


def test_weekly_extra_failure_marks_partial_but_continues(weekly):
    vds, calls, mp = weekly

    def boom(name, timeout, pick="first"):
        calls.append(name)
        if name == "etf_flow_calc.py":
            raise RuntimeError("exit=1 boom")
        return "ok"

    mp.setattr(vds, "_run_backend_script", boom)
    r = vds.sync_v5_weekly(log=lambda _t: None)
    assert r["ok"] is False
    assert r["weekly_extra"]["etf_flow"] == {"error": "exit=1 boom"}
    assert "main" in calls and "etf_scoring.py" in calls  # 一步失败不阻塞后续


def test_weekly_astock_health_warning_is_not_failure(weekly):
    vds, _, mp = weekly
    mp.setattr(vds, "_astock_health", lambda: {"warning": "⚠️接口失效 2/30"})
    r = vds.sync_v5_weekly(log=lambda _t: None)
    assert r["ok"] is True


def test_tushare_event_sync_logs_each_part(monkeypatch):
    import services.tushare_event_sync as tes

    monkeypatch.setattr(tes, "_code_map", lambda conn: {})
    monkeypatch.setattr(tes, "_active_stocks", lambda conn, ids: [(1, "000001", "SZ")])
    for fn in ("sync_pledge_detail", "sync_share_float", "sync_repurchase", "sync_holder_trade", "sync_margin_detail"):
        monkeypatch.setattr(tes, fn, lambda *a, **k: {"rows": 0})
    for fn in ("sync_pledge_stat", "sync_holdernumber", "sync_cyq_perf"):
        monkeypatch.setattr(tes, fn, lambda *a, **k: {"rows": 1})
    lines: list[str] = []
    r = tes.sync_tushare_event_data(conn=sqlite3.connect(":memory:"), skip_per_stock=False, log=lines.append)
    assert r["cyq_perf"] == {"rows": 1}
    assert any("tushare cyq_perf(按日全市场) 开始" in ln for ln in lines)
    assert sum("tushare" in ln and "s {" in ln for ln in lines) == 8  # 8 个子项各一条耗时


# ── 模拟盘卖单 ──────────────────────────────────────────────────────────────


@pytest.fixture()
def pf_db(tmp_path, monkeypatch):
    import services.portfolio_svc as ps

    db = tmp_path / "afr.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE stocks (id INTEGER PRIMARY KEY, code TEXT, name TEXT, is_active INTEGER)")
    conn.executemany("INSERT INTO stocks VALUES (?,?,?,1)", [(1, "300806", "甲"), (2, "688001", "乙")])
    ps._ensure_tables(conn)
    conn.execute(
        "INSERT INTO portfolios (id, name, initial_cash, cash, default_strategy) VALUES (10, 'm', 1e6, 1e6, 'momentum')"
    )
    conn.commit()
    conn.close()

    def _connect(*a, **k):
        c = sqlite3.connect(db)
        return c

    monkeypatch.setattr(ps, "connect_db", _connect)
    return db, ps


def _add_lot(db, sid, shares, buy_date):
    c = sqlite3.connect(db)
    c.execute(
        "INSERT INTO portfolio_lots (portfolio_id, stock_id, shares, avg_cost, buy_date) VALUES (10,?,?,10,?)",
        (sid, shares, buy_date),
    )
    c.commit()
    c.close()


def _add_order(db, code, signal, execute, shares=300, kind="momentum_sell"):
    c = sqlite3.connect(db)
    cur = c.execute(
        """INSERT INTO portfolio_pending_orders (portfolio_id, kind, signal_date, execute_date, code, shares, reason)
           VALUES (10,?,?,?,?,?,'momentum_crash')""",
        (kind, signal, execute, code, shares),
    )
    c.commit()
    oid = cur.lastrowid
    c.close()
    return oid


def test_queue_momentum_skips_code_with_any_pending_sell(pf_db, monkeypatch):
    """回归:11/23 每日任务以新执行日 11-24 再入队 220–223,和待执行的 206–209 重复。"""
    db, ps = pf_db
    _add_order(db, "300806", "2026-11-20", "2026-11-23")
    sig = {"code": "300806", "name": "甲", "shares": 300, "sellable_shares": 300}
    sig2 = {"code": "688001", "name": "乙", "shares": 200, "sellable_shares": 200}
    monkeypatch.setattr(ps, "_scan_momentum_crashes_for_portfolio", lambda conn, pf: {"signals": [sig, sig2]})
    monkeypatch.setattr(ps, "_exec_date_after_signal", lambda *a: "2026-11-24")
    r = ps.queue_momentum_crashes()
    assert [d["code"] for d in r["details"]] == ["688001"]
    c = sqlite3.connect(db)
    assert c.execute("SELECT COUNT(*) FROM portfolio_pending_orders WHERE code='300806'").fetchone()[0] == 1
    c.close()


def test_queue_turtle_exit_also_dedups_across_dates(pf_db, monkeypatch):
    db, ps = pf_db
    c = sqlite3.connect(db)
    c.execute("UPDATE portfolios SET default_strategy='turtle' WHERE id=10")
    c.commit()
    c.close()
    _add_order(db, "300806", "2026-11-20", "2026-11-23", kind="turtle_sell")
    sig = {"code": "300806", "name": "甲", "shares": 300, "sellable_shares": 300, "exit_reason": "x"}
    monkeypatch.setattr(ps, "_scan_turtle_exits_for_portfolio", lambda conn, pf: {"signals": [sig]})
    monkeypatch.setattr(ps, "_exec_date_after_signal", lambda *a: "2026-11-24")
    assert ps.queue_turtle_exits()["queued"] == 0


@pytest.fixture()
def executor(pf_db, monkeypatch):
    db, ps = pf_db
    traded: list[str] = []

    def fake_trade(pid, code, action, shares, **kw):
        traded.append(code)
        return {"price": 10.0}

    monkeypatch.setattr(ps, "trade", fake_trade)
    from types import SimpleNamespace

    monkeypatch.setattr(ps, "get_market_context", lambda conn: SimpleNamespace(mode="open", session_label="盘中"))
    import services.trade_pricing as tp

    monkeypatch.setattr(tp, "open_prices_ready", lambda conn, d: True)  # 开盘价就绪检查见 test_p15_open_price
    import services.trade_calendar as tc

    monkeypatch.setattr(tc, "_open_dates", set())  # 不读真实库(CI 无 afr.db):空日历退化为周一到周五
    return db, ps, traded


def _status(db, oid):
    c = sqlite3.connect(db)
    row = c.execute("SELECT status, reason FROM portfolio_pending_orders WHERE id=?", (oid,)).fetchone()
    c.close()
    return row


def test_orphan_sell_with_zero_position_is_cancelled_not_retried(executor):
    db, ps, traded = executor
    oid = _add_order(db, "300806", "2026-09-30", "2026-10-08")  # 孪生单已成交,无持仓
    r = ps.execute_pending_orders_at_open(as_of="2026-11-24")
    assert traded == [] and r["errors"] == []
    assert [x["order_id"] for x in r["cancelled"]] == [oid]
    status, reason = _status(db, oid)
    assert status == "cancelled" and "持仓为0" in reason


def test_sell_against_rebought_position_is_cancelled(executor):
    """隐患:过期单按旧执行日价格卖掉信号日之后才买回的新仓位。"""
    db, ps, traded = executor
    _add_lot(db, 1, 300, "2026-11-10")
    oid = _add_order(db, "300806", "2026-09-30", "2026-10-08")
    ps.execute_pending_orders_at_open(as_of="2026-11-24")
    assert traded == []
    assert _status(db, oid)[0] == "cancelled"


def test_normal_sell_still_executes(executor):
    db, ps, traded = executor
    _add_lot(db, 1, 300, "2026-11-10")
    oid = _add_order(db, "300806", "2026-11-23", "2026-11-24")
    r = ps.execute_pending_orders_at_open(as_of="2026-11-24")
    assert traded == ["300806"] and r["cancelled"] == []
    assert _status(db, oid)[0] == "executed"
