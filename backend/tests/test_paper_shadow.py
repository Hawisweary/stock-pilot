"""D5 新旧引擎并行对比:旧流程结果不受影响,一致 / 不一致都能如实记下来。"""
import json
import os
import random
import sqlite3
import sys
from datetime import date, timedelta

import pytest

sys.path.insert(0, os.path.dirname(__file__))
from test_portfolio_svc import patch_db, svc  # noqa: E402,F401

from services import paper_shadow  # noqa: E402

CODES = [f"00000{i}" for i in range(1, 10)]


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.setattr("services.data_sources.tencent_quote", lambda codes: {})
    monkeypatch.delenv("AFR_PAPER_SHADOW", raising=False)
    paper_shadow._buffer.clear()
    yield
    paper_shadow._buffer.clear()


def _db():
    import config

    c = sqlite3.connect(config.DB_PATH)
    c.row_factory = sqlite3.Row
    return c


def _runs():
    c = _db()
    try:
        return [dict(r) for r in c.execute("SELECT * FROM paper_shadow_runs ORDER BY id")]
    except sqlite3.OperationalError:
        return []
    finally:
        c.close()


def _state(pid):
    c = _db()
    try:
        return ([tuple(r) for r in c.execute("SELECT action,code,shares,price,cash_delta FROM trade_journal WHERE portfolio_id=? ORDER BY id", (pid,))],
                c.execute("SELECT cash FROM portfolios WHERE id=?", (pid,)).fetchone()[0])
    finally:
        c.close()


def _pick(monkeypatch, picks):
    rows = [{"code": c, "score": s, "name": c, "stock_id": 0} for c, s in picks]
    monkeypatch.setattr("services.portfolio_svc.select_top_n_dicts", lambda **k: (rows, None))
    monkeypatch.setattr("services.portfolio_svc.select_sector_rebalance", lambda *a, **k: (rows, set(), [], None))


def _hold(svc, pid, code, shares, day="2026-01-05"):  # noqa: F811
    c = _db()
    c.execute("INSERT INTO portfolio_lots (portfolio_id,stock_id,shares,avg_cost,buy_date) SELECT ?,id,?,10,? FROM stocks WHERE code=?", (pid, shares, day, code))
    svc._sync_positions_from_lots(c, pid)
    c.commit()
    c.close()


@pytest.mark.parametrize("seed", range(40))
def test_random_rebalances_match(svc, monkeypatch, seed):  # noqa: F811
    """开盘调仓:算股数用的是上一交易日开盘价、成交用当天实时开盘价、总资产用实时价,三种价都不同,也必须一致。"""
    rng = random.Random(seed)
    today, before = date.today().isoformat(), (date.today() - timedelta(days=1)).isoformat()
    c = _db()
    live = {}
    c.execute("DELETE FROM stock_daily_quotes")
    for code in CODES:
        sid = c.execute("SELECT id FROM stocks WHERE code=?", (code,)).fetchone()[0]
        prev = round(rng.uniform(3, 250), 2)
        c.execute("INSERT INTO stock_daily_quotes (stock_id,trade_date,open,close,high,low,volume,change_pct) VALUES (?,?,?,?,?,?,1e6,0)",
                  (sid, before, round(prev * rng.uniform(0.95, 1.05), 2), prev, prev, prev))
        o = round(prev * (1 + rng.choice([0.1, -0.1, *[rng.uniform(-0.09, 0.09) for _ in range(5)]])), 2)
        if rng.random() < 0.9:                                                     # 其余停牌:没有实时行情
            live[code] = {"open": o, "price": round(o * rng.uniform(0.98, 1.02), 2), "limit_up": round(prev * 1.1, 2), "limit_down": round(prev * 0.9, 2)}
    c.commit()
    c.close()
    monkeypatch.setattr("services.data_sources.tencent_quote", lambda codes: {k: live[k] for k in codes if k in live})
    monkeypatch.setattr("services.trade_pricing._fetch_realtime", lambda code: live.get(code))
    monkeypatch.setattr("services.trade_pricing._realtime_is_for", lambda *a: True)
    pid = svc.create_portfolio("a", initial_cash=200_000)["id"]
    for code in rng.sample(CODES, 4):
        _hold(svc, pid, code, rng.choice([100, 300, 130, 800]), rng.choice(["2026-01-05", before, today]))
    svc.update_portfolio_settings(pid, max_weight_pct=rng.choice([30, 50]))
    _pick(monkeypatch, [(x, float(rng.randrange(50, 100))) for x in rng.sample(CODES, rng.randrange(1, 6))])
    res = svc.build_from_top_n(pid, strategy="sector_rotation" if seed % 3 == 0 else "composite", pos_style=rng.choice(["equal", "weighted"]),
                               price_mode="open", as_of_trade_date=today)
    assert "error" not in res, res
    runs = _runs()
    assert len(runs) == 1 and runs[0]["kind"] == "rebalance" and json.loads(runs[0]["diffs"]) == [], runs
    assert len(json.loads(runs[0]["live"])["fills"]) == len(_state(pid)[0])


@pytest.mark.parametrize("broken", ["begin", "quote", "end", "engine", "flush", "off"])
def test_live_result_is_untouched(svc, monkeypatch, broken):  # noqa: F811
    """对比的任何一环出错,旧流程的成交和现金都和没有对比时一样。"""
    _pick(monkeypatch, [("000001", 90.0), ("000002", 80.0)])
    got = []
    for name in ("ok", broken):
        boom = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("坏了"))  # noqa: E731
        if name in ("begin", "quote", "end"):
            monkeypatch.setattr(paper_shadow, name, paper_shadow._safe(boom))
        elif name == "engine":
            monkeypatch.setattr(paper_shadow, "run_engine", boom)
        elif name == "flush":
            monkeypatch.setattr(paper_shadow, "_DDL", "不是 SQL")
        elif name == "off":
            monkeypatch.setenv("AFR_PAPER_SHADOW", "0")
        pid = svc.create_portfolio(name, initial_cash=100_000)["id"]
        _hold(svc, pid, "000003", 100)
        res = svc.build_from_top_n(pid, top_n=2)
        assert "error" not in res
        got.append(_state(pid))
    assert got[0] == got[1] and len(got[0][0]) == 3
    assert paper_shadow._active.get() is None
    if broken == "engine":
        assert "新引擎出错" in _runs()[-1]["diffs"] and _runs()[-1]["same"] == 0
    elif broken == "flush":
        assert len(paper_shadow._buffer) == 1                      # 留到下次
    elif broken == "off":
        assert len(_runs()) == 1


def test_difference_is_reported(svc, monkeypatch):  # noqa: F811
    _pick(monkeypatch, [("000001", 90.0)])
    real = paper_shadow.rebalance
    monkeypatch.setattr(paper_shadow, "rebalance", lambda acct, targets, *a, **k: real(acct, [("000002", 90.0)], *a, **k))
    pid = svc.create_portfolio("a")["id"]
    svc.build_from_top_n(pid, top_n=1)
    d = json.loads(_runs()[0]["diffs"])
    assert any(x.startswith("买 000001") for x in d) and _runs()[0]["same"] == 0


def test_single_trades(svc):  # noqa: F811
    pid = svc.create_portfolio("a", initial_cash=20_000)["id"]
    svc.trade(pid, "000001", "buy", 300)
    svc.trade(pid, "000001", "buy", 5000)                                     # 超过单只上限:两边都拒绝
    svc.trade(pid, "000001", "sell", 300)                                     # 今天买的不能卖:两边都拒绝
    svc.trade(pid, "999999", "buy", 100)                                      # 没有这只股票:不比
    runs = _runs()
    assert [r["kind"] for r in runs] == ["trade"] * 3 and all(r["same"] for r in runs)
    assert [bool(json.loads(r["live"])["rejected"]) for r in runs] == [False, True, True]


def test_exit_order_inside_outer_transaction(svc):  # noqa: F811
    """海龟 / 动量出场单:外层事务没提交时不写库(否则会互相等锁),提交后补写。"""
    pid = svc.create_portfolio("a")["id"]
    _hold(svc, pid, "000001", 300)
    today = date.today().isoformat()
    c = _db()
    c.execute("INSERT INTO portfolio_pending_orders (portfolio_id,kind,signal_date,execute_date,code,shares,reason) VALUES (?,?,?,?,?,?,?)",
              (pid, "turtle_sell", "2026-01-06", today, "000001", 300, "turtle_exit"))
    c.commit()
    c.close()
    r = svc.execute_pending_orders_at_open(force=True)
    assert r["turtle_exits"] == 1, r
    runs = _runs()
    assert len(runs) == 1 and runs[0]["same"] == 1 and not paper_shadow._buffer


def test_replay_and_report(svc, monkeypatch, capsys):  # noqa: F811
    import config
    from scripts import paper_shadow_report as rep

    _pick(monkeypatch, [("000001", 90.0), ("000002", 80.0)])
    svc.build_from_top_n(svc.create_portfolio("a")["id"], top_n=2)
    monkeypatch.setattr(sys, "argv", ["x", "--db", config.DB_PATH, "--replay"])
    assert rep.main() == 0
    out = capsys.readouterr().out
    assert "1 次、2 笔成交" in out and "0 次和当时不同" in out
