"""回测股票池加回退市股(去掉幸存者偏差),持仓股退市后按最后收盘价卖出(临时库,打分打桩)"""
from __future__ import annotations

import sqlite3
from datetime import date, timedelta

import pytest

N_DATES = 50
DAYS = 40
DELIST_IDX = 25  # 回测窗口里第 25 天是退市股最后一个交易日
DELISTED = "600099"
ACTIVE = ["600010", "600011"]


@pytest.fixture(autouse=True)
def _no_beta_health(monkeypatch):
    from services import beta_health

    monkeypatch.setattr(beta_health, "attach_meta", lambda result: result)


def _trade_dates() -> list[str]:
    out: list[str] = []
    d = date.today()
    while len(out) < N_DATES:
        if d.weekday() < 5:
            out.append(d.strftime("%Y-%m-%d"))
        d -= timedelta(days=1)
    return sorted(out)


def _setup(tmp_path, monkeypatch):
    from services import backtest_engine

    dates_all = _trade_dates()
    window = dates_all[-DAYS:]
    last_day = window[DELIST_IDX]

    db = str(tmp_path / "delist.db")
    conn = sqlite3.connect(db)
    conn.executescript(
        """
        CREATE TABLE stocks (id INTEGER PRIMARY KEY, code TEXT, name TEXT, industry_sw TEXT, is_active INTEGER);
        CREATE TABLE stock_daily_quotes (stock_id INTEGER, trade_date TEXT, close REAL, volume REAL,
                                         high REAL, low REAL, open REAL, change_pct REAL);
        """
    )
    conn.execute("INSERT INTO stocks VALUES (1, ?, '活跃A', '行业', 1)", (ACTIVE[0],))
    conn.execute("INSERT INTO stocks VALUES (2, ?, '活跃B', '行业', 1)", (ACTIVE[1],))
    conn.execute("INSERT INTO stocks VALUES (3, ?, '退市股', '行业', 0)", (DELISTED,))
    for dt in dates_all:
        for sid, px in ((1, 20.0), (2, 30.0)):
            conn.execute("INSERT INTO stock_daily_quotes VALUES (?, ?, ?, 1e5, ?, ?, ?, 0)", (sid, dt, px, px, px, px))
        if dt <= last_day:
            # 退市股一路跌,最后一天收 2 元
            px = 10.0 if dt < window[DELIST_IDX - 3] else 2.0
            conn.execute("INSERT INTO stock_daily_quotes VALUES (3, ?, ?, 1e5, ?, ?, ?, 0)", (dt, px, px, px, px))
    conn.commit()
    conn.close()

    import config

    monkeypatch.setattr(config, "DB_PATH", db)
    monkeypatch.setattr(backtest_engine, "DB_PATH", db)
    # 退市股分最高,一直想持有它
    monkeypatch.setattr(
        backtest_engine, "compute_backtest_day_scores",
        lambda *, available, **_kw: {c: (100.0 if c == DELISTED else 50.0) for c in available},
    )
    captured: dict = {}
    orig = backtest_engine._calc_metrics

    def capture(daily_records, dates_, trades, *args, **kwargs):
        captured["trades"], captured["daily"] = list(trades), list(daily_records)
        return orig(daily_records, dates_, trades, *args, **kwargs)

    monkeypatch.setattr(backtest_engine, "_calc_metrics", capture)
    return backtest_engine, window, last_day, captured


def _run(engine):
    r = engine.run_backtest(days=DAYS, top_n=1, lookback=5, strategy="momentum", rebalance="daily",
                            apply_costs=False, apply_slippage_cost=False)
    assert "error" not in r, r.get("error")
    return r


def test_delisted_stock_in_universe_and_liquidated(tmp_path, monkeypatch):
    engine, window, last_day, captured = _setup(tmp_path, monkeypatch)
    _run(engine)
    d_trades = [t for t in captured["trades"] if t["code"] == DELISTED]
    assert any(t["action"] == "BUY" for t in d_trades), "退市股应在股票池里"
    exits = [t for t in d_trades if t.get("reason") == "delisted"]
    assert len(exits) == 1
    # 最后交易日之后的第一个交易日按最后收盘价 2 元卖出
    assert exits[0]["date"] == window[DELIST_IDX + 1] and exits[0]["price"] == pytest.approx(2.0)
    # 卖出后不再持有,资金能买别的
    after = [t for t in captured["trades"] if t["date"] > exits[0]["date"] and t["action"] == "BUY"]
    assert after and all(t["code"] in ACTIVE for t in after)
    # 跌到 2 元的亏损体现在净值里
    assert captured["daily"][-1]["value"] < 100000 * 0.5


def test_switch_off_excludes_delisted(tmp_path, monkeypatch):
    engine, window, last_day, captured = _setup(tmp_path, monkeypatch)
    monkeypatch.setattr(engine, "BACKTEST_INCLUDE_DELISTED", False)
    _run(engine)
    assert not [t for t in captured["trades"] if t["code"] == DELISTED]


def test_arctic_delisted_codes(monkeypatch):
    import pandas as pd

    from services import arctic_store as st
    from services import research_quotes as rq

    days = pd.to_datetime(["2026-12-01", "2026-12-02", "2026-12-03"])
    rows = [(d, "600010.SH") for d in days] + [(days[0], "600099.SH"), (days[1], "600099.SH")] + \
           [(days[0], "000088.SZ")] + [(d, "300001.SZ") for d in days]
    idx = pd.MultiIndex.from_tuples(rows, names=["trade_date", "ts_code"])
    df = pd.DataFrame({"close": 1.0}, index=idx)
    monkeypatch.setattr(st, "read_panel", lambda *a, **k: df)
    # 600010 活跃;600099、000088 窗口里停止交易;300001 交易到最后一天(不在活跃池里也不算退市)
    assert rq.arctic_delisted_codes("2026-12-01", "2026-12-03", ["600010"], lib=object()) == ["000088", "600099"]


def test_equal_weight_benchmark_keeps_delisted_at_last_close(tmp_path, monkeypatch):
    engine, window, last_day, captured = _setup(tmp_path, monkeypatch)
    r = _run(engine)
    # 三只等权:20 元、30 元不动,退市股 10 → 2 元:(1 + 1 + 0.2) / 3 − 1 = −26.67%
    assert r["benchmark"]["return_pct"] == pytest.approx(-26.67, abs=0.01)
    curve = r["benchmark_curve"]
    assert curve[-1]["value"] == pytest.approx(100000 * 2.2 / 3, rel=1e-4)
    # 退市后曲线不再下跳(按最后收盘价计,不按 0 计)
    assert min(p["value"] for p in curve) == pytest.approx(curve[-1]["value"], rel=1e-4)
