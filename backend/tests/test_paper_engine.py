"""D5 统一引擎:记账规则、美股规则、流水重放,以及和现在的模拟盘调仓逐笔对照。"""
import os
import random
import sqlite3
import sys
from datetime import date, timedelta

import pytest

sys.path.insert(0, os.path.dirname(__file__))
from test_portfolio_svc import patch_db, svc  # noqa: E402,F401

from services.paper_engine import Account, Rejected, rebalance, replay, risk_check, rules  # noqa: E402

D1, D2 = "2026-12-01", "2026-12-02"


def cn(cash=100_000.0):
    return Account(rules("cn_a"), cash)


def us(cash=10_000.0):
    return Account(rules("us"), cash)


def test_cn_t1_and_fifo():
    a = cn()
    a.buy("000001", 200, 10, D1)
    with pytest.raises(Rejected, match="今天可卖 0"):
        a.sell("000001", 100, 10, D1)
    a.buy("000001", 100, 12, D2)
    a.sell("000001", 200, 11, D2)                       # 只能卖昨天那批
    assert [(x.shares, x.day) for x in a.lots] == [(100, D2)]
    with pytest.raises(Rejected, match="持仓不足"):
        a.sell("000001", 500, 11, "2026-12-03")


def test_cn_costs_and_lot():
    a = cn()
    f = a.buy("000001", 100, 10, D1)
    assert f.fee == pytest.approx(5.01) and a.cash == pytest.approx(100_000 - 1005.01)   # 最低佣金 5 元 + 过户费
    f = a.sell("000001", 100, 10, D2)
    assert f.tax == pytest.approx(0.5)
    with pytest.raises(Rejected, match="整数倍"):
        a.buy("000001", 50, 10, D1)


def test_buy_shrinks_to_cash():
    a = cn(2_500)
    assert a.buy("000001", 1000, 10, D1).shares == 200 and a.cash >= 0
    with pytest.raises(Rejected, match="资金不足"):
        a.buy("000001", 100, 10, D1)


def test_us_same_day_single_share_no_limit():
    a = us()
    a.buy("AAPL", 3, 200, D1)
    assert a.sell("AAPL", 1, 260, D1).cash_delta == 260       # 当天能卖、1 股起、没有费用
    assert a.cash == 10_000 - 600 + 260
    assert a.rules.currency == "USD" and a.rules.blocked("buy", "AAPL", 300, 100, D1) is None
    assert cn().rules.blocked("buy", "000001", 11.0, 10.0, D1) and not cn().rules.blocked("buy", "300001", 11.0, 10.0, D1)


def test_unknown_market():
    with pytest.raises(ValueError):
        rules("hk")


def test_corporate_action_only_before_ex_day():
    a = cn()
    a.buy("000001", 100, 10, D1)
    a.buy("000001", 100, 10, D2)
    cash = a.cash
    got = a.corporate_action("000001", D2, cash_per_share=0.5, ratio=0.3)
    assert [f.action for f in got] == ["DIVIDEND", "BONUS"] and a.cash == pytest.approx(cash + 50)
    assert a.shares("000001") == 230
    a.sell("000001", 230, 10, "2026-12-03")                   # 零股一次卖完
    assert a.shares("000001") == 0


def test_risk_check():
    a = cn(10_000)
    assert "单票" in risk_check(a, "000001", 400, 10, {})
    a = cn(1_000_000)
    assert risk_check(a, "000001", 1000, 10, {}) is None
    assert "现金" in risk_check(a, "000001", 98_000, 10, {}, max_weight_pct=100)


def test_rebalance_us_market():
    a = us()
    a.buy("OLD", 10, 100, D1)
    fills, skipped = rebalance(a, [("AAPL", 2), ("MSFT", 1), ("HALT", 1), ("BRK", 1)], D1, {"OLD": 100, "AAPL": 200, "MSFT": 333, "BRK": 700},
                               {"OLD": 100, "AAPL": 200, "MSFT": 333, "BRK": 700})
    assert [f.action for f in fills] == ["SELL", "BUY", "BUY", "BUY"]     # 当天买的也能换掉
    assert fills[1].shares == 12 and skipped == [{"code": "HALT", "reason": "停牌或没有行情"}]
    assert a.cash > 0


def test_rebalance_limit_up_down_cn():
    a = cn()
    a.buy("000001", 1000, 10, D1)
    fills, skipped = rebalance(a, [("000002", 1)], D2, {"000001": 9.0, "000002": 11.0}, {"000001": 9.0, "000002": 11.0},
                               {"000001": 10.0, "000002": 10.0})
    assert not fills and {s["reason"] for s in skipped} == {"跌停，卖不出", "涨停，买不进"}


def test_replay_flags_problems():
    row = lambda i, act, n, px, day, delta: {"id": i, "action": act, "code": "000001", "shares": n, "price": px, "trade_date": day, "cash_delta": delta}  # noqa: E731
    a, issues = replay([row(1, "BUY", 100, 10, D1, -1005.01), row(2, "SELL", 100, 10, D2, 994.49)], "cn_a", 100_000)
    assert not issues and not a.lots and a.cash == pytest.approx(99_989.48)
    _, issues = replay([row(1, "BUY", 100, 10, D1, -1000.30)], "cn_a", 100_000)          # P11 以前的费率
    assert not issues
    _, issues = replay([row(1, "BUY", 150, 10, D1, -1400), row(2, "SELL", 200, 10, D1, 1990)], "cn_a", 1_000)
    assert {"不是整手", "费用对不上", "卖超", "现金变负"} <= {i["kind"] for i in issues}


def test_replay_skips_manual_notes():
    note = {"id": 1, "action": "BUY", "code": "000001", "shares": 100, "price": 10, "trade_date": D1, "cash_delta": None}
    a, issues = replay([note], "cn_a", 1_000)
    assert a.cash == 1_000 and not a.lots and not issues


@pytest.mark.parametrize("seed", range(40))
def test_same_as_live_rebalance(svc, monkeypatch, seed):  # noqa: F811
    """同一个账户、同一份目标名单:新引擎和 portfolio_svc.build_from_top_n 的成交、现金、持仓、成本必须一样。"""
    import config

    monkeypatch.setattr("services.data_sources.tencent_quote", lambda codes: {})
    rng = random.Random(seed)
    codes = [f"00000{i}" for i in range(1, 10)]
    today, before = date.today().isoformat(), (date.today() - timedelta(days=1)).isoformat()
    conn = sqlite3.connect(config.DB_PATH)
    prices, prev = {}, {}
    for c in codes:
        prev[c] = round(rng.uniform(3, 250), 2)
        prices[c] = round(prev[c] * (1 + rng.choice([0.1, -0.1, *[rng.uniform(-0.09, 0.09) for _ in range(6)]])), 2)
        sid = conn.execute("SELECT id FROM stocks WHERE code=?", (c,)).fetchone()[0]
        conn.execute("UPDATE stock_daily_quotes SET open=?, close=? WHERE stock_id=?", (prices[c], prices[c], sid))
        conn.execute("INSERT INTO stock_daily_quotes (stock_id,trade_date,open,close,high,low,volume,change_pct) VALUES (?,?,?,?,?,?,1e6,0)",
                     (sid, before, prev[c], prev[c], prev[c], prev[c]))
    conn.commit()
    pf = svc.create_portfolio("x", initial_cash=200_000)["id"]
    acct = cn(200_000)
    for c in rng.sample(codes, 5):
        n, day = rng.randrange(1, 12) * 100, rng.choice([before, before, before, today])
        px = prev[c]
        if n * px > acct.cash * 0.5:
            continue
        f = acct.buy(c, n, px, day)
        sid = conn.execute("SELECT id FROM stocks WHERE code=?", (c,)).fetchone()[0]
        conn.execute("INSERT INTO portfolio_lots (portfolio_id,stock_id,shares,avg_cost,buy_date) VALUES (?,?,?,?,?)", (pf, sid, f.shares, acct.lots[-1].cost, day))
    svc._sync_positions_from_lots(conn, pf)
    conn.execute("UPDATE portfolios SET cash=? WHERE id=?", (acct.cash, pf))
    conn.commit()
    order = [r[0] for r in conn.execute("SELECT s.code FROM portfolio_positions p JOIN stocks s ON s.id=p.stock_id WHERE p.portfolio_id=? AND p.shares>0", (pf,))]
    acct.lots.sort(key=lambda x: order.index(x.code))
    picks = [(c, float(rng.randrange(50, 100))) for c in rng.sample(codes, rng.randrange(2, 6))]
    style, sector = rng.choice(["equal", "weighted"]), seed % 3 == 0
    picked = [{"code": c, "score": s, "name": c, "stock_id": 0} for c, s in picks]
    monkeypatch.setattr("services.portfolio_svc.select_top_n_dicts", lambda **k: (picked, None))
    monkeypatch.setattr("services.portfolio_svc.select_sector_rebalance", lambda *a, **k: (picked, set(), [], None))
    res = svc.build_from_top_n(pf, top_n=len(picks), strategy="sector_rotation" if sector else "composite", pos_style=style)
    assert "error" not in res, res

    fills, skipped = rebalance(acct, picks, today, prices, prices, prev, style=style, trim_to_target=sector)
    live = conn.execute("SELECT action, code, shares, price, cash_delta FROM trade_journal WHERE portfolio_id=? ORDER BY id", (pf,)).fetchall()
    assert [(f.action, f.code, f.shares) for f in fills] == [tuple(r[:3]) for r in live], (skipped, res)
    for f, r in zip(fills, live):
        assert f.price == pytest.approx(r[3], abs=1e-4) and f.cash_delta == pytest.approx(r[4], abs=0.02)
    assert acct.cash == pytest.approx(conn.execute("SELECT cash FROM portfolios WHERE id=?", (pf,)).fetchone()[0], abs=0.05)
    db = {r[0]: r[1:] for r in conn.execute("SELECT s.code, p.shares, p.avg_cost FROM portfolio_positions p JOIN stocks s ON s.id=p.stock_id WHERE p.portfolio_id=?", (pf,))}
    mine = acct.positions()
    assert {c: p["shares"] for c, p in mine.items()} == {c: r[0] for c, r in db.items()}
    assert all(p["avg_cost"] == pytest.approx(db[c][1], abs=0.002) for c, p in mine.items())
    conn.close()
