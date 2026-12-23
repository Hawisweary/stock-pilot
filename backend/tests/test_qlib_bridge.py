"""qlib 撮合桥接:成本口径和自研引擎的现金流一致;涨跌停、真实手数、清仓按持仓。不联网。"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

pytest.importorskip("qlib")

from services import qlib_bridge as qb  # noqa: E402
from services.trading_costs import cost_model  # noqa: E402

DAYS = pd.bdate_range("2026-03-02", periods=8)


@pytest.fixture(scope="module")
def provider(tmp_path_factory):
    """两只股票:A 复权价恒 20、factor=2(真实价 10);B 第 3 天开盘涨停。"""
    root = tmp_path_factory.mktemp("qlib") / "cn"
    (root / "calendars").mkdir(parents=True)
    (root / "instruments").mkdir()
    (root / "calendars" / "day.txt").write_text("\n".join(d.strftime("%Y-%m-%d") for d in DAYS) + "\n")
    rng = f"{DAYS[0]:%Y-%m-%d}\t{DAYS[-1]:%Y-%m-%d}"
    (root / "instruments" / "all.txt").write_text(f"SH600001\t{rng}\nSZ000002\t{rng}\n")
    n = len(DAYS)
    base = {"volume": np.full(n, 1e6), "change": np.zeros(n), "limit_down_open": np.zeros(n)}
    up = np.zeros(n)
    up[2] = 1
    for code, px, fac, lim in (("sh600001", 20.0, 2.0, np.zeros(n)), ("sz000002", 5.0, 1.0, up)):
        d = root / "features" / code
        d.mkdir(parents=True)
        f = {**base, "open": np.full(n, px), "close": np.full(n, px), "factor": np.full(n, fac), "limit_up_open": lim}
        for k, v in f.items():
            np.concatenate([[0.0], v]).astype("<f4").tofile(d / f"{k}.day.bin")
    qb.init(str(root))
    return str(root)


def _orders(*rows):
    return pd.DataFrame(rows, columns=["date", "code", "action", "amount", "clear"])


def _day(i):
    return DAYS[i].strftime("%Y-%m-%d")


def test_cost_matches_own_cash_flow(provider):
    cm = cost_model("cn_a")
    o = _orders((_day(1), "SH600001", "BUY", 5000.0, False), (_day(3), "SH600001", "SELL", 5000.0, True))
    nav, fills = qb.replay(o, _day(0), _day(6), 1_000_000, cm)
    s, gross = cm.slippage, 5000 * 20.0
    cash = 1_000_000 - gross * (1 + s) - cm.buy_fees(gross * (1 + s))
    cash += gross * (1 - s) - cm.sell_fees(gross * (1 - s))
    assert nav.iloc[-1] == pytest.approx(cash, abs=0.05)
    assert len(fills) == 2 and not qb.unfilled(fills)


def test_open_limit_blocks_buy_and_later_sell_has_nothing(provider):
    o = _orders((_day(2), "SZ000002", "BUY", 1000.0, False), (_day(4), "SZ000002", "SELL", 1000.0, True))
    nav, fills = qb.replay(o, _day(0), _day(6), 100_000, cost_model("cn_a"))
    assert [f.got for f in fills] == [0, 0] and fills[1].held == 0
    assert nav.iloc[-1] == 100_000


def test_buys_round_to_real_lots(provider):
    """factor=2:复权 60 股 = 真实 120 股 → 100 股 = 复权 50 股;关掉整手规则就按原数。"""
    o = _orders((_day(1), "SH600001", "BUY", 60.0, False))
    assert qb.replay(o, _day(0), _day(6), 100_000, cost_model("cn_a"))[1][0].got == pytest.approx(50)
    assert qb.replay(o, _day(0), _day(6), 100_000, cost_model("cn_a"), trade_unit=None)[1][0].got == pytest.approx(60)


def test_end_on_last_calendar_day_is_refused(provider):
    with pytest.raises(ValueError, match="最后一天"):
        qb.replay(_orders((_day(1), "SH600001", "BUY", 100.0, False)), _day(0), _day(7), 1e5, cost_model("cn_a"))
