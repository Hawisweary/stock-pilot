"""2026-12-07:「动量因子」公式只留动量;量能平稳项拆成独立策略 volume_stability。"""
from __future__ import annotations

import math
import sqlite3

import pytest

from services import strategy_selector as ss


def _closes(n=25, step=0.01, start=10.0):
    out, c = [], start
    for _ in range(n):
        out.append(round(c, 4))
        c *= 1 + step
    return out


def _rows_desc(closes, volumes):
    rows = [(f"2026-11-{i + 1:02d}", c, v) for i, (c, v) in enumerate(zip(closes, volumes))]
    return list(reversed(rows))


def test_momentum_score_is_pure_momentum():
    closes = _closes(step=0.01)
    flat = [1000.0] * len(closes)
    spike = flat[:-1] + [5000.0]  # 当天放量 5 倍:旧公式量能项会大幅变化
    a = ss._momentum_score_from_quotes(_rows_desc(closes, flat))
    b = ss._momentum_score_from_quotes(_rows_desc(closes, spike))
    assert a == b  # 成交量不再影响动量分
    mom10 = sum(closes[i] / closes[i - 1] - 1 for i in range(len(closes) - 10, len(closes)))
    assert a == pytest.approx(100 / (1 + math.exp(-ss.MOMENTUM_SCORE_K * mom10)), abs=0.01)
    assert 70 < a < 80  # 10 日涨约 10% → 约 73 分


def test_momentum_flat_is_50_and_bounded():
    flat = [10.0] * 25
    vols = [1000.0] * 25
    assert ss._momentum_score_from_quotes(_rows_desc(flat, vols)) == 50.0
    up = _closes(step=0.08)
    sc = ss._momentum_score_from_quotes(_rows_desc(up, vols))
    assert 99 < sc <= 100


def test_momentum_crash_filter_kept():
    # 前段小涨、近 10 日急跌:10 日动量比 20 日还差 → 崩溃剔除
    down = _closes(n=15, step=0.005) + _closes(n=10, step=-0.03, start=10.5)
    assert ss._momentum_score_from_quotes(_rows_desc(down, [1000.0] * 25)) is None
    # 匀速下跌不算崩溃,只是分低
    steady = ss._momentum_score_from_quotes(_rows_desc(_closes(step=-0.02), [1000.0] * 25))
    assert steady is not None and steady < 20


def test_volume_stability_score():
    closes = _closes(step=0.0)
    flat = [1000.0] * 25
    assert ss._volume_stability_score_from_quotes(_rows_desc(closes, flat)) == 100.0
    # 价格怎么走都不影响量能分
    assert ss._volume_stability_score_from_quotes(_rows_desc(_closes(step=0.05), flat)) == 100.0
    spike = flat[:-1] + [3000.0]
    avg = sum(spike) / len(spike)
    exp = round(10 / (abs(3000.0 / avg - 1) + 0.1), 2)
    assert ss._volume_stability_score_from_quotes(_rows_desc(closes, spike)) == exp
    assert exp < 10
    halted = flat[:-1] + [0.0]
    assert ss._volume_stability_score_from_quotes(_rows_desc(closes, halted)) is None


def test_backtest_scores_match_live():
    closes = _closes(n=21, step=0.007)
    vols = [1000.0 + 37 * i for i in range(21)]
    dates = [f"2026-11-{i + 1:02d}" for i in range(21)]
    series = {d: {"close": c, "volume": v} for d, c, v in zip(dates, closes, vols)}
    rows = _rows_desc(closes, vols)
    assert ss.momentum_backtest_score(series, dates, 20, 20) == ss._momentum_score_from_quotes(rows)
    assert ss.volume_stability_backtest_score(series, dates, 20, 20) == ss._volume_stability_score_from_quotes(rows)


def test_price_backtest_calc_factors_delegates():
    from services.price_backtest import calc_factors

    closes = _closes(n=21, step=0.004)
    dates = [f"d{i:02d}" for i in range(21)]
    series = {d: {"close": c, "volume": 100.0} for d, c in zip(dates, closes)}
    assert calc_factors(series, dates, 20, 20) == ss.momentum_backtest_score(series, dates, 20, 20)


def test_registry_has_volume_stability():
    from services.strategy_registry import get_meta, is_valid_strategy, list_strategies, resolve_for_trading_rules

    meta = get_meta("volume_stability")
    assert meta.kind == "volume" and meta.label == "量能平稳"
    assert is_valid_strategy("volume_stability")
    assert resolve_for_trading_rules("volume_stability") == ("volume_stability", "volume_stability")
    ids = [s["id"] for s in list_strategies(portfolio_only=True)]
    assert ids.index("volume_stability") == ids.index("momentum") + 1


def test_compute_backtest_day_scores_volume():
    closes = _closes(n=25, step=0.0)
    dates = [f"2026-11-{i + 1:02d}" for i in range(25)]
    quotes = {
        "A": {d: {"close": c, "volume": 1000.0} for d, c in zip(dates, closes)},
        "B": {d: {"close": c, "volume": 1000.0 if i < 24 else 4000.0} for i, (d, c) in enumerate(zip(dates, closes))},
    }
    out = ss.compute_backtest_day_scores(
        strategy="volume_stability", quotes=quotes, dates=dates, di=24, dt=dates[-1],
        available={"A": 1.0, "B": 1.0}, lookback=20, min_score=50.0,
    )
    assert out == {"A": 100.0}


@pytest.fixture
def quote_db(tmp_path, monkeypatch):
    monkeypatch.delenv("AFR_LIVE_ENGINE", raising=False)
    p = tmp_path / "q.db"
    conn = sqlite3.connect(p)
    conn.executescript(
        """CREATE TABLE stocks (id INTEGER PRIMARY KEY, code TEXT, name TEXT, is_active INTEGER);
           CREATE TABLE stock_daily_quotes (stock_id INTEGER, trade_date TEXT, close REAL, volume REAL);
           CREATE TABLE market_regime_daily (trade_date TEXT, regime TEXT);"""
    )
    # 1 号:涨得多但当天放量;2 号:横盘、量能平稳;3 号:小涨、量稳
    specs = {1: (0.015, True), 2: (0.0, False), 3: (0.004, False)}
    for sid, (step, spike) in specs.items():
        conn.execute("INSERT INTO stocks VALUES (?,?,?,1)", (sid, f"00000{sid}", f"S{sid}"))
        for i, c in enumerate(_closes(n=25, step=step)):
            v = 5000.0 if (spike and i == 24) else 1000.0
            conn.execute("INSERT INTO stock_daily_quotes VALUES (?,?,?,?)", (sid, f"2026-11-{i + 1:02d}", c, v))
    conn.execute("INSERT INTO market_regime_daily VALUES ('2026-11-25','oscillation')")
    conn.commit()
    conn.row_factory = sqlite3.Row
    yield conn
    conn.close()


def test_select_top_n_momentum_vs_volume(quote_db):
    mom, err = ss.select_top_n(quote_db, strategy="momentum", top_n=3, min_score=50.0)
    assert err is None
    assert [s.code for s in mom] == ["000001", "000003", "000002"]
    vol, err = ss.select_top_n(quote_db, strategy="volume_stability", top_n=3, min_score=50.0)
    assert err is None
    assert {s.code for s in vol} == {"000002", "000003"}  # 放量的 1 号被量能平稳剔除


def test_momentum_bear_bonus_only_applies_to_momentum(quote_db):
    quote_db.execute("INSERT INTO market_regime_daily VALUES ('2026-11-26','strong_trend_down')")
    mom, _ = ss.select_top_n(quote_db, strategy="momentum", top_n=3, min_score=50.0)
    assert [s.code for s in mom] == ["000001"]  # 熊市门槛 65:只剩 10 日涨约 16% 的 1 号
    vol, _ = ss.select_top_n(quote_db, strategy="volume_stability", top_n=3, min_score=50.0)
    assert len(vol) == 2


def test_polars_precompute_matches_python(tmp_path, monkeypatch):
    pytest.importorskip("polars")
    from services import backtest_vector

    monkeypatch.delenv("AFR_RESEARCH_ENGINE", raising=False)
    p = tmp_path / "v.db"
    conn = sqlite3.connect(p)
    conn.executescript(
        """CREATE TABLE stocks (id INTEGER PRIMARY KEY, code TEXT, name TEXT, is_active INTEGER);
           CREATE TABLE stock_daily_quotes (stock_id INTEGER, trade_date TEXT, close REAL, volume REAL);"""
    )
    conn.execute("INSERT INTO stocks VALUES (1,'000001','S1',1)")
    closes = [10 * (1 + 0.01 * math.sin(i / 3)) * (1.003 ** i) for i in range(30)]
    dates = [f"2026-10-{i + 1:02d}" for i in range(30)]
    for d, c in zip(dates, closes):
        conn.execute("INSERT INTO stock_daily_quotes VALUES (1,?,?,1000)", (d, c))
    conn.commit()
    conn.close()
    monkeypatch.setattr(backtest_vector, "DB_PATH", str(p))
    _, snap = backtest_vector.precompute_price_factors(dates[0], dates[-1], lookback=20)
    series = {d: {"close": c, "volume": 1000.0} for d, c in zip(dates, closes)}
    for idx in (20, 25, 29):
        py = ss.momentum_score_from_closes(closes[max(0, idx - 20): idx + 1])
        pl_sc = snap["000001"].get(dates[idx])
        if py is None:
            assert pl_sc is None
        else:
            assert pl_sc == pytest.approx(py, abs=0.01)


# ---- 2026-12-08:低波动候选策略(只开放回测) ----

def test_low_volatility_score():
    vols = [1000.0] * 25
    calm = [10 * (1 + 0.005 * ((-1) ** i)) for i in range(25)]
    wild = [10 * (1 + 0.04 * ((-1) ** i)) for i in range(25)]
    a = ss._low_volatility_score_from_quotes(_rows_desc(calm, vols))
    b = ss._low_volatility_score_from_quotes(_rows_desc(wild, vols))
    assert a > b and 0 < b < a <= 100
    assert ss._low_volatility_score_from_quotes(_rows_desc([10.0] * 25, vols)) is None  # 价格不动
    assert ss._low_volatility_score_from_quotes(_rows_desc(calm, vols[:-1] + [0.0])) is None  # 当天停牌


def test_low_volatility_backtest_matches_live_and_registry():
    from services.strategy_registry import get_meta, is_valid_strategy, list_strategies

    closes = [10 * (1 + 0.01 * ((-1) ** i)) * (1.002 ** i) for i in range(21)]
    vols = [1000.0] * 21
    dates = [f"2026-11-{i + 1:02d}" for i in range(21)]
    series = {d: {"close": c, "volume": v} for d, c, v in zip(dates, closes, vols)}
    assert ss.low_volatility_backtest_score(series, dates, 20, 20) == ss._low_volatility_score_from_quotes(_rows_desc(closes, vols))
    meta = get_meta("low_volatility")
    assert meta.kind == "lowvol" and not meta.portfolio_ready
    assert not is_valid_strategy("low_volatility")  # 不能设成模拟盘策略
    assert "low_volatility" in [s["id"] for s in list_strategies()]
    assert "low_volatility" not in [s["id"] for s in list_strategies(portfolio_only=True)]
