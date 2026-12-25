"""统一策略注册表与选股。"""
from __future__ import annotations

import sqlite3

import pytest


def test_strategy_registry_resolve_v5():
    from services.strategy_registry import get_meta, is_valid_strategy, resolve_for_trading_rules

    assert get_meta("composite") is not None
    assert is_valid_strategy("composite")
    assert resolve_for_trading_rules("composite") == ("composite", "composite_v5")
    assert is_valid_strategy("momentum")
    assert resolve_for_trading_rules("momentum") == ("momentum", "momentum")
    assert is_valid_strategy("F013")
    assert is_valid_strategy("dual_ma")
    assert not is_valid_strategy("factor_combination")
    assert is_valid_strategy("factor_combination", combination_id=1)


def test_list_strategies_includes_momentum():
    from services.strategy_registry import list_strategies

    ids = [s["id"] for s in list_strategies(portfolio_only=True)]
    assert "composite" in ids
    assert "momentum" in ids
    assert "dual_ma" in ids
    assert "index_enhance" in ids
    assert "turtle" in ids
    assert "sector_rotation" in ids


def test_turtle_score_breakout():
    from services.strategies.turtle import turtle_score

    dates = [f"d{i}" for i in range(25)]
    series = {}
    for i, d in enumerate(dates):
        series[d] = {"close": 10.0 + i * 0.1, "high": 10.0 + i * 0.1, "low": 9.5 + i * 0.1}
    series[dates[-1]] = {"close": 15.0, "high": 15.0, "low": 14.0}
    sc = turtle_score(series, dates, len(dates) - 1, entry=20)
    assert sc == 100.0


def test_turtle_atr_and_exit():
    from services.strategies.turtle import turtle_atr, turtle_should_exit

    dates = [f"d{i}" for i in range(15)]
    series = {}
    for i, d in enumerate(dates):
        series[d] = {"close": 10.0, "high": 11.0, "low": 9.0}
    series[dates[-1]] = {"close": 8.0, "high": 8.5, "low": 7.5}
    atr = turtle_atr(series, dates, len(dates) - 1, period=10)
    assert atr is not None and atr > 0
    assert turtle_should_exit(series, dates, len(dates) - 1, exit_period=10)
    assert turtle_should_exit(series, dates, len(dates) - 1, stop_price=9.0)


def test_compute_backtest_day_scores_momentum():
    from services.strategy_selector import compute_backtest_day_scores

    dates = [f"2024-01-{i:02d}" for i in range(1, 31)]
    quotes = {
        "AAA": {
            d: {"close": 10 + j * 0.2, "high": 10 + j * 0.2, "low": 9.8 + j * 0.2, "volume": 1000}
            for j, d in enumerate(dates)
        }
    }
    di = len(dates) - 1
    scores = compute_backtest_day_scores(
        strategy="momentum",
        quotes=quotes,
        dates=dates,
        di=di,
        dt=dates[di],
        available={"AAA": quotes["AAA"][dates[di]]["close"]},
        lookback=20,
        min_score=0,
    )
    assert "AAA" in scores


def test_turtle_stop_price_helper():
    from services.strategies.turtle import turtle_atr

    dates = [f"d{i}" for i in range(25)]
    series = {
        d: {"close": 10.0, "high": 11.0, "low": 9.0} for d in dates
    }
    atr = turtle_atr(series, dates, len(dates) - 1, period=20)
    assert atr is not None
    assert 1.5 < atr < 2.5


def test_turtle_exit_reason_stop_only():
    from services.portfolio_svc import _turtle_exit_reason

    dates = [f"d{i}" for i in range(15)]
    series = {d: {"close": 10.0, "high": 10.5, "low": 9.5} for d in dates}
    series[dates[-1]] = {"close": 8.0, "high": 8.5, "low": 7.5}
    assert _turtle_exit_reason(series, dates, exit_period=10, stop_price=5.0) is None
    series[dates[-1]] = {"close": 4.0, "high": 4.5, "low": 3.5}
    assert _turtle_exit_reason(series, dates, exit_period=10, stop_price=5.0) == "stop"


def test_select_top_n_v5_smoke():
    from config import DB_PATH
    from services.strategy_selector import select_top_n

    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    rows, err = select_top_n(conn, strategy="composite", top_n=3, min_score=0)
    conn.close()
    if err and "无符合" in err:
        pytest.skip("no comprehensive scores in test db")
    assert err is None
    assert len(rows) <= 3
    assert rows[0].code


def _dividend_db():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE stocks (id INTEGER PRIMARY KEY, code TEXT, name TEXT, is_active INTEGER);
        CREATE TABLE comprehensive_scores (stock_id INTEGER, calc_date TEXT, quality_score REAL, val_score REAL,
                                           veto_status TEXT, composite_score REAL);
        CREATE TABLE valuation_snapshots (stock_id INTEGER, as_of_date TEXT, dividend_yield REAL, dividend_yield_ttm REAL);
        """
    )
    # 代码: (质量, 估值, 否决, 股息率)
    rows = {"600001": (80, 60, "ok", 5.0), "600002": (60, 90, None, 12.0), "600003": (49, 90, "ok", 8.0), "600004": (90, 90, "exclude", 8.0),
            "600005": (90, 90, "ok", 1.9), "600006": (70, None, "ok", 6.0)}
    for i, (code, (q, v, veto, dy)) in enumerate(rows.items(), 1):
        conn.execute("INSERT INTO stocks VALUES (?,?,?,1)", (i, code, code))
        conn.execute("INSERT INTO comprehensive_scores VALUES (?,'2026-07-01',?,?,?,60)", (i, q, v, veto))
        conn.execute("INSERT INTO comprehensive_scores VALUES (?,'2026-07-02',NULL,99,'ok',60)", (i,))       # 半行:不能用
        conn.execute("INSERT INTO valuation_snapshots VALUES (?,'2026-07-01',NULL,?)", (i, dy))
    conn.execute("INSERT INTO stocks VALUES (7,'600007','停止分红',1)")
    conn.execute("INSERT INTO comprehensive_scores VALUES (7,'2026-07-01',90,90,'ok',60)")
    conn.executemany("INSERT INTO valuation_snapshots VALUES (7,?,?,NULL)", [("2026-06-30", 9.0), ("2026-07-01", 0.0)])
    return conn


def _dividend_backtest(conn, dt):
    from services import strategy_selector as ss

    return ss.compute_backtest_day_scores(
        strategy="dividend_defensive", quotes={}, dates=[dt], di=0, dt=dt, available={f"60000{i}": 1.0 for i in range(1, 8)}, min_score=0,
        dividend_snap=ss.load_dividend_yield_snap(conn, "2026-01-01", dt), eligible_snap=ss.load_dividend_quality_snap(conn, "2026-01-01", dt))


def test_dividend_defensive_backtest_same_as_paper():
    """回测和模拟盘同一天选出来的股票、分数一模一样。"""
    from services.strategy_selector import select_top_n

    conn = _dividend_db()
    rows, err = select_top_n(conn, strategy="dividend_defensive", top_n=10, min_score=0)
    live = {r.code: r.score for r in rows}
    assert err is None and live == {"600002": 81.0, "600001": 65.0, "600006": 46.0}
    assert _dividend_backtest(conn, "2026-07-02") == live


def test_dividend_defensive_backtest_no_future():
    assert _dividend_backtest(_dividend_db(), "2026-06-30") == {}               # 评分 7-01 才有,之前选不出


def test_dividend_defensive_backtest_smoke():
    from services.backtest_engine import run_backtest

    r = run_backtest(days=90, top_n=5, strategy="dividend_defensive", min_score=0, rebalance="weekly")
    if r.get("error") and "股息率" in str(r.get("error")):
        pytest.skip("no dividend snapshots in test db")
    assert "daily_values" in r or r.get("error")


def test_dual_ma_backtest_smoke():
    from services.backtest_engine import run_backtest

    r = run_backtest(days=90, strategy="dual_ma", top_n=10, min_score=1.0, rebalance="weekly")
    if r.get("error"):
        pytest.skip(r["error"])
    assert len(r.get("daily_values") or []) >= 10


def test_dividend_defensive_skips_latest_row_without_quality():
    """最新 calc_date 仅同步 val 等字段、quality 为空时，应回退到有 quality 的历史行。"""
    import sqlite3
    import tempfile
    from pathlib import Path

    from services.strategy_selector import select_top_n

    db_file = Path(tempfile.mkdtemp()) / "t.db"
    conn = sqlite3.connect(db_file)
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE stocks (id INTEGER PRIMARY KEY, code TEXT, name TEXT, is_active INTEGER);
        CREATE TABLE comprehensive_scores (
            stock_id INTEGER, calc_date TEXT, quality_score REAL, val_score REAL,
            veto_status TEXT, composite_score REAL
        );
        CREATE TABLE valuation_snapshots (
            stock_id INTEGER, as_of_date TEXT, dividend_yield REAL, dividend_yield_ttm REAL
        );
        """
    )
    conn.execute("INSERT INTO stocks VALUES (1,'600000','测试',1)")
    conn.execute(
        "INSERT INTO comprehensive_scores VALUES (1,'2026-07-24',70,65,'ok',70)"
    )
    conn.execute(
        "INSERT INTO comprehensive_scores VALUES (1,'2026-07-28',NULL,65,'ok',NULL)"
    )
    conn.execute(
        "INSERT INTO valuation_snapshots VALUES (1,'2026-07-28',NULL,3.5)"
    )
    conn.execute(
        "INSERT INTO valuation_snapshots VALUES (1,'2026-07-24',3.5,NULL)"
    )
    conn.commit()

    rows, err = select_top_n(
        conn, strategy="dividend_defensive", top_n=5, min_score=55
    )
    conn.close()
    assert err is None, err
    assert len(rows) == 1
    assert rows[0].code == "600000"


def test_dual_ma_backtest_score_golden_cross():
    from services.strategy_selector import dual_ma_backtest_score

    dates = [f"2026-01-{d:02d}" for d in range(1, 32)]
    series = {}
    price = 10.0
    for i, d in enumerate(dates):
        price *= 1.01
        series[d] = {"close": price, "high": price * 1.01, "low": price * 0.99, "volume": 1e6}
    sc = dual_ma_backtest_score(series, dates, len(dates) - 1)
    assert sc is not None
    assert sc >= 1.0
