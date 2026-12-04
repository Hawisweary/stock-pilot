"""price_backtest / backtest_engine 停牌处理测试(不联网、不读真实库)

和 test_backtest_vector_suspension.py 同一场景、同一口径:
持仓股 600001 中途停牌几天,停牌期间策略已想卖它。预期:
- 不崩(price_backtest 原先调仓卖出时 available[code] 直接 KeyError)
- 停牌日不交易,继续持有;复牌后才卖出
- 停牌期间持仓按最近收盘价估值,净值不凭空下跌(两个引擎原先都按 0 元计)

两种停牌表现都覆盖:当天整行缺失;当天有行但成交量为 0。
每只股票价格恒定(各不相同,用来在打分桩里认出是哪只)、不计交易成本 → 正确实现下净值恒为 10 万。
"""
from __future__ import annotations

import sqlite3
from datetime import date, timedelta

import pytest

SUSPENDED = "600001"
# code -> (名称, 恒定价格, 基础分);停牌股的分数按日期另算
STOCKS = {
    SUSPENDED: ("停牌股", 10.0, None),
    "600002": ("持有股A", 20.0, 90.0),
    "600003": ("备选股B", 30.0, 80.0),
    "600004": ("备选股C", 40.0, 70.0),
    "600005": ("备选股D", 50.0, 60.0),
}
PRICE_TO_CODE = {price: code for code, (_, price, _) in STOCKS.items()}
N_DATES = 60
LOOKBACK = 5
TOP_N = 2
INITIAL = 100000.0


@pytest.fixture(autouse=True)
def _no_beta_health(monkeypatch):
    """run_backtest 末尾 attach_meta 会读库查数据健康度,与停牌无关,桩成原样返回。"""
    from services import beta_health

    monkeypatch.setattr(beta_health, "attach_meta", lambda result: result)


def _trade_dates() -> list[str]:
    """截至今天的最近 N_DATES 个工作日(落在引擎按 date.today() 算的取数窗口内)。"""
    out: list[str] = []
    d = date.today()
    while len(out) < N_DATES:
        if d.weekday() < 5:
            out.append(d.strftime("%Y-%m-%d"))
        d -= timedelta(days=1)
    return sorted(out)


def _make_db(tmp_path, monkeypatch, susp_dates: set[str], mode: str) -> str:
    db_path = str(tmp_path / "suspension.db")
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE stocks (id INTEGER PRIMARY KEY, code TEXT, name TEXT,
                             industry_sw TEXT, is_active INTEGER DEFAULT 1);
        CREATE TABLE stock_daily_quotes (stock_id INTEGER, trade_date TEXT, close REAL, volume REAL);
        """
    )
    for i, (code, (name, price, _)) in enumerate(STOCKS.items(), start=1):
        conn.execute("INSERT INTO stocks VALUES (?, ?, ?, '测试行业', 1)", (i, code, name))
        for dt in _trade_dates():
            if code == SUSPENDED and dt in susp_dates:
                if mode == "missing":
                    continue  # 停牌日整行缺失
                conn.execute("INSERT INTO stock_daily_quotes VALUES (?, ?, ?, 0)", (i, dt, price))
                continue  # 停牌日用前收盘价补行,成交量 0
            conn.execute("INSERT INTO stock_daily_quotes VALUES (?, ?, ?, 100000)", (i, dt, price))
    conn.commit()
    conn.close()

    # 兜底:任何按 config.DB_PATH 取库的代码也只会读到这个临时库
    import config

    monkeypatch.setattr(config, "DB_PATH", db_path)
    return db_path


def _score(code: str, dt: str, susp_start: str, resume: str) -> float:
    if code != SUSPENDED:
        return STOCKS[code][2]
    # 停牌前分数最高(会被买入),停牌起分数最低(策略想卖)
    return 100.0 if dt < susp_start else 1.0


def _assert_suspension_handled(trades, daily_records, susp_dates: set[str], resume: str):
    susp_start = min(susp_dates)
    s_trades = sorted((t for t in trades if t["code"] == SUSPENDED), key=lambda t: t["date"])

    def net_shares(before: str) -> int:
        return sum(
            (t["shares"] if t["action"] == "BUY" else -t["shares"]) for t in s_trades if t["date"] < before
        )

    # 进入停牌时确实持有(否则没覆盖到"持仓停牌")
    assert net_shares(susp_start) > 0
    # 停牌日没有任何该股票的交易记录
    assert not [t for t in s_trades if t["date"] in susp_dates]
    # 复牌后卖出清仓
    assert s_trades[-1]["action"] == "SELL" and s_trades[-1]["date"] >= resume
    assert net_shares("9999-12-31") == 0

    by_date = {r["date"]: r["value"] for r in daily_records}
    for dt in susp_dates:
        assert by_date[dt] == pytest.approx(INITIAL), f"{dt} 停牌日净值异常: {by_date[dt]}"
    assert all(v == pytest.approx(INITIAL) for v in by_date.values())


# ─── price_backtest.run_price_backtest ────────────────────────────────────────


@pytest.mark.parametrize("mode", ["missing", "zero_volume"])
def test_price_backtest_suspended_holding(tmp_path, monkeypatch, mode):
    from services import price_backtest

    days = 60
    dates = _trade_dates()
    offset = max(0, len(dates) - 1 - int(days * 0.65))  # 与引擎相同的切片规则
    # 切片后:调仓间隔 2,第 6 天买入停牌股,9~15 停牌,16(调仓日)复牌
    susp_dates = set(dates[offset + 9: offset + 16])
    susp_start, resume = min(susp_dates), dates[offset + 16]

    db_path = _make_db(tmp_path, monkeypatch, susp_dates, mode)
    monkeypatch.setattr(price_backtest, "DB_PATH", db_path)

    def fake_calc_factors(series, dates_, idx, lookback):
        code = PRICE_TO_CODE[next(iter(series.values()))["close"]]
        return _score(code, dates_[idx], susp_start, resume)

    monkeypatch.setattr(price_backtest, "calc_factors", fake_calc_factors)

    captured: dict = {}
    orig_calc = price_backtest.calc_metrics

    def capture(daily_records, dates_, trades, *args, **kwargs):
        captured["daily_records"], captured["trades"] = list(daily_records), list(trades)
        return orig_calc(daily_records, dates_, trades, *args, **kwargs)

    monkeypatch.setattr(price_backtest, "calc_metrics", capture)

    result = price_backtest.run_price_backtest(days=days, top_n=TOP_N, lookback=LOOKBACK)
    assert "error" not in result
    _assert_suspension_handled(captured["trades"], captured["daily_records"], susp_dates, resume)
    assert result["final_value"] == pytest.approx(INITIAL)


# ─── backtest_engine.run_backtest ─────────────────────────────────────────────


@pytest.mark.parametrize("mode", ["missing", "zero_volume"])
def test_backtest_engine_suspended_holding(tmp_path, monkeypatch, mode):
    from services import backtest_engine

    days = 40
    dates = _trade_dates()[-days:]  # 引擎取最近 days 个交易日
    # 每日调仓,第 5 天起买入停牌股,9~15 停牌,16 复牌
    susp_dates = set(dates[9:16])
    susp_start, resume = min(susp_dates), dates[16]

    db_path = _make_db(tmp_path, monkeypatch, susp_dates, mode)
    monkeypatch.setattr(backtest_engine, "DB_PATH", db_path)

    def fake_day_scores(*, available, dt, **_kwargs):
        # 和真实打分一样只给当天有收盘价的股票打分
        return {c: _score(c, dt, susp_start, resume) for c in available}

    monkeypatch.setattr(backtest_engine, "compute_backtest_day_scores", fake_day_scores)

    captured: dict = {}
    orig_calc = backtest_engine._calc_metrics

    def capture(daily_records, dates_, trades, *args, **kwargs):
        captured["daily_records"], captured["trades"] = list(daily_records), list(trades)
        return orig_calc(daily_records, dates_, trades, *args, **kwargs)

    monkeypatch.setattr(backtest_engine, "_calc_metrics", capture)

    result = backtest_engine.run_backtest(
        days=days,
        top_n=TOP_N,
        lookback=LOOKBACK,
        strategy="momentum",
        rebalance="daily",
        apply_costs=False,
        apply_slippage_cost=False,
        exec_mode="close",
    )
    assert "error" not in result, result.get("error")
    _assert_suspension_handled(captured["trades"], captured["daily_records"], susp_dates, resume)


def test_backtest_engine_holdings_marked_at_last_close_when_suspended_on_last_day(tmp_path, monkeypatch):
    """回测最后一天持仓仍在停牌:期末净值和持仓明细都按最近收盘价,而不是 0 / 成本价。"""
    from services import backtest_engine

    days = 40
    dates = _trade_dates()[-days:]
    susp_dates = set(dates[-4:])  # 最后 4 天停牌,到回测结束都没复牌
    susp_start = min(susp_dates)

    db_path = _make_db(tmp_path, monkeypatch, susp_dates, "missing")
    monkeypatch.setattr(backtest_engine, "DB_PATH", db_path)
    monkeypatch.setattr(
        backtest_engine,
        "compute_backtest_day_scores",
        lambda *, available, dt, **_kw: {c: _score(c, dt, susp_start, "9999-12-31") for c in available},
    )
    captured: dict = {}
    orig_calc = backtest_engine._calc_metrics

    def capture(daily_records, dates_, trades, *args, **kwargs):
        captured["daily_records"], captured["holdings"] = list(daily_records), args[6]
        return orig_calc(daily_records, dates_, trades, *args, **kwargs)

    monkeypatch.setattr(backtest_engine, "_calc_metrics", capture)

    # 有滑点:买入成本价 ≠ 收盘价,才能区分"按成本价"和"按最近收盘价"
    result = backtest_engine.run_backtest(
        days=days, top_n=TOP_N, lookback=LOOKBACK, strategy="momentum", rebalance="daily",
        apply_costs=False, apply_slippage_cost=True, exec_mode="close",
    )
    assert "error" not in result, result.get("error")
    held = {h["code"]: h for h in captured["holdings"]}
    assert SUSPENDED in held
    assert held[SUSPENDED]["price"] == pytest.approx(STOCKS[SUSPENDED][1])
    # 停牌日净值不因停牌股按 0 计而断崖下跌(滑点只会带来很小的损耗)
    vals = [r["value"] for r in captured["daily_records"]]
    assert min(vals) > INITIAL * 0.99
