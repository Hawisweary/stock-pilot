"""回测按真实股数取整手、按真实价格比涨跌停、历史 ST 用当时的幅度(2026-12-23,和 qlib 对账发现的两处)。"""
import pandas as pd
import pytest

from services import backtest_engine as be
from services.trading_rules import trade_allowed


def test_floor_lot_uses_real_shares():
    # 10 送 10 之前:复权价是真实价的一半 → 300 复权股 = 150 真实股 → 100 真实股 = 200 复权股
    assert be._floor_lot(300, 0.5) == 200
    assert be._floor_lot(399.9999999, 1.0) == 399.9999999 // 100 * 100 + 100     # 浮点误差不吃掉一手
    assert be._floor_lot(99, 1.0) == 0


def test_trade_row_shows_real_shares_and_price():
    r = be._trade_row("2024-08-01", "600519", "x", "BUY", 200.0, 5.0, 0.5, reason="r")
    assert r["shares"] == 100 and r["price"] == 10.0 and r["reason"] == "r"       # 金额不变:1000


def test_mark_st_by_history(monkeypatch):
    from services import cn_reference as ref

    names = pd.DataFrame([{"ts_code": "600001.SH", "is_st": True, "start_date": pd.Timestamp("2024-05-06"), "end_date": pd.Timestamp("2024-05-07")},
                          {"ts_code": "600002.SH", "is_st": True, "start_date": pd.NaT, "end_date": pd.NaT}])
    monkeypatch.setattr(ref, "load_names", lambda *a, **k: (names, "arctic"))
    q = {c: {d: {} for d in ("2024-05-05", "2024-05-06", "2024-05-08")} for c in ("600001", "600002", "600003")}
    assert be.mark_st(q) == "arctic"
    assert [bool(e.get("is_st")) for e in q["600001"].values()] == [False, True, False]
    assert all(e["is_st"] for e in q["600002"].values()) and not any(q["600003"].values())


@pytest.mark.parametrize("day,ok", [("2024-05-06", False), ("2026-07-06", True)])
def test_st_five_percent_until_rule_change(day, ok):
    q = {"volume": 1, "change_pct": 5.0, "is_st": True}
    assert trade_allowed("buy", q, code="600001", trade_date=day) is ok
    assert trade_allowed("buy", {**q, "is_st": False}, code="600001", trade_date=day)


def test_at_limit_wins_over_percent():
    q = {"volume": 1, "change_pct": 4.7, "at_limit": "up"}                        # 1.49 → 1.56:四舍五入后的涨停价
    assert not trade_allowed("buy", q, code="600001") and trade_allowed("sell", q, code="600001")
