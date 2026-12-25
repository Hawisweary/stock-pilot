"""送股后会出现零股:清仓时必须能一次卖完,否则这只股票永远卖不掉。"""
import os
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(__file__))
from test_portfolio_svc import patch_db, svc  # noqa: E402,F401


def _odd(svc, shares=130):
    import config

    pid = svc.create_portfolio("a")["id"]
    with sqlite3.connect(config.DB_PATH) as c:
        c.execute("INSERT INTO portfolio_lots (portfolio_id,stock_id,shares,avg_cost,buy_date) VALUES (?,1,?,10,'2026-01-05')", (pid, shares))
        svc._sync_positions_from_lots(c, pid)
    return pid


def test_sell_all_odd_shares(svc):  # noqa: F811
    pid = _odd(svc)
    assert svc.trade(pid, "000001", "sell", 130).get("shares") == 130
    assert not svc.get_portfolio(pid)["positions"]


def test_partial_odd_sell_and_odd_buy_still_refused(svc):  # noqa: F811
    pid = _odd(svc, 230)
    assert "整数倍" in svc.trade(pid, "000001", "sell", 50)["error"]
    assert "整数倍" in svc.trade(pid, "000001", "buy", 30)["error"]
    assert svc.trade(pid, "000001", "sell", 130)["shares"] == 130             # 零头和整手一起卖
    assert svc.trade(pid, "000001", "sell", 100)["shares"] == 100


def test_rebalance_exits_odd_position(svc, monkeypatch):  # noqa: F811
    monkeypatch.setattr("services.data_sources.tencent_quote", lambda codes: {})
    pid = _odd(svc)
    monkeypatch.setattr("services.portfolio_svc.select_top_n_dicts", lambda **k: ([{"code": "000002", "score": 90.0, "name": "x", "stock_id": 2}], None))
    r = svc.build_from_top_n(pid, top_n=1)
    assert [s["code"] for s in r["sold"]] == ["000001"], r
