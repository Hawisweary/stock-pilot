"""backtest_engine 次日开盘成交不偷看当天(不联网、不读真实库)

以前 exec_mode="next_open" 用当天收盘算信号、又在当天开盘成交,等于开盘前就知道当天涨跌。
现在:
- next_open:信号用前一交易日收盘后的数据,在当天开盘成交;涨跌停看开盘价相对昨收
- close(旧口径):信号和成交都在当天收盘,不变
"""
from __future__ import annotations

import sqlite3
from datetime import date, timedelta

import pytest

N_DATES = 50
DAYS = 40
LOOKBACK = 5
X_IDX = 20  # 回测窗口里第 X_IDX 天是"开盘涨停 / 收盘涨停"那天

OPEN_LIMIT = "600012"   # X 日开盘就涨停(+10%),收盘只涨 2%:开盘买不进
CLOSE_LIMIT = "600013"  # X 日开盘平开,收盘涨停(+10%):开盘能买进(以前按收盘涨停拦掉)
BASE = ["600010", "600011"]
CODES = BASE + [OPEN_LIMIT, CLOSE_LIMIT]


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


def _bars(code: str, dt: str, x_date: str) -> tuple[float, float, float]:
    """(open, close, change_pct)"""
    if code == OPEN_LIMIT:
        if dt < x_date:
            return 10.0, 10.0, 0.0
        if dt == x_date:
            return 11.0, 10.2, 2.0
        return 10.2, 10.2, 0.0
    if code == CLOSE_LIMIT:
        if dt < x_date:
            return 10.0, 10.0, 0.0
        if dt == x_date:
            return 10.0, 11.0, 10.0
        return 11.0, 11.0, 0.0
    p = 20.0 if code == "600010" else 30.0
    return p, p, 0.0


def _setup(tmp_path, monkeypatch):
    from services import backtest_engine

    dates_all = _trade_dates()
    window = dates_all[-DAYS:]
    x_date = window[X_IDX]

    db_path = str(tmp_path / "lookahead.db")
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE stocks (id INTEGER PRIMARY KEY, code TEXT, name TEXT,
                             industry_sw TEXT, is_active INTEGER DEFAULT 1);
        CREATE TABLE stock_daily_quotes (stock_id INTEGER, trade_date TEXT, close REAL, volume REAL,
                                         high REAL, low REAL, open REAL, change_pct REAL);
        """
    )
    for i, code in enumerate(CODES, start=1):
        conn.execute("INSERT INTO stocks VALUES (?, ?, ?, '测试行业', 1)", (i, code, code))
        for dt in dates_all:
            op, cl, chg = _bars(code, dt, x_date)
            conn.execute(
                "INSERT INTO stock_daily_quotes VALUES (?, ?, ?, 100000, ?, ?, ?, ?)",
                (i, dt, cl, max(op, cl), min(op, cl), op, chg),
            )
    conn.commit()
    conn.close()

    import config

    monkeypatch.setattr(config, "DB_PATH", db_path)
    monkeypatch.setattr(backtest_engine, "DB_PATH", db_path)

    calls: list[tuple[int, str]] = []
    sig_date = window[X_IDX - 1]

    def fake_day_scores(*, available, dt, di, dates, **_kw):
        assert dates[di] == dt
        calls.append((di, dt))
        # X 前一天收盘后:两只"X 日"股票分最高;其它日子只看基础股
        if dt == sig_date:
            return {c: (100.0 if c in (OPEN_LIMIT, CLOSE_LIMIT) else 10.0) for c in available}
        return {c: (90.0 if c in BASE else 1.0) for c in available}

    monkeypatch.setattr(backtest_engine, "compute_backtest_day_scores", fake_day_scores)

    captured: dict = {}
    orig_calc = backtest_engine._calc_metrics

    def capture(daily_records, dates_, trades, *args, **kwargs):
        captured["trades"] = list(trades)
        return orig_calc(daily_records, dates_, trades, *args, **kwargs)

    monkeypatch.setattr(backtest_engine, "_calc_metrics", capture)
    return backtest_engine, window, x_date, calls, captured


def _run(engine, exec_mode):
    result = engine.run_backtest(
        days=DAYS, top_n=2, lookback=LOOKBACK, strategy="momentum", rebalance="daily",
        apply_costs=False, apply_slippage_cost=False, exec_mode=exec_mode,
    )
    assert "error" not in result, result.get("error")
    return result


def test_next_open_signals_use_previous_close(tmp_path, monkeypatch):
    engine, window, x_date, calls, captured = _setup(tmp_path, monkeypatch)
    _run(engine, "next_open")

    sig_dates = {dt for _, dt in calls}
    assert calls, "没有调用打分"
    # 最后一个交易日收盘后的信号没有下一个开盘可成交,不该被算
    assert window[-1] not in sig_dates
    # 每一笔成交都发生在信号日的下一个交易日
    idx = {d: i for i, d in enumerate(window)}
    for t in captured["trades"]:
        prev = window[idx[t["date"]] - 1]
        assert prev in sig_dates, f"{t['date']} 的成交找不到前一交易日 {prev} 的信号"


def test_next_open_limit_check_uses_open_price(tmp_path, monkeypatch):
    engine, window, x_date, calls, captured = _setup(tmp_path, monkeypatch)
    _run(engine, "next_open")

    x_buys = {t["code"]: t for t in captured["trades"] if t["date"] == x_date and t["action"] == "BUY"}
    # 开盘就涨停:买不进
    assert OPEN_LIMIT not in x_buys
    # 开盘平开、收盘涨停:按开盘价 10 元买进
    assert CLOSE_LIMIT in x_buys
    assert x_buys[CLOSE_LIMIT]["price"] == pytest.approx(10.0)


def test_close_mode_unchanged_signal_same_day(tmp_path, monkeypatch):
    engine, window, x_date, calls, captured = _setup(tmp_path, monkeypatch)
    _run(engine, "close")

    sig_dates = {dt for _, dt in calls}
    # 收盘口径:当天收盘出信号、当天收盘成交
    for t in captured["trades"]:
        assert t["date"] in sig_dates
    # X 前一天收盘就选中这两只、当天收盘价 10 元成交
    sig = window[X_IDX - 1]
    buys = {t["code"] for t in captured["trades"] if t["date"] == sig and t["action"] == "BUY"}
    assert {OPEN_LIMIT, CLOSE_LIMIT} <= buys
