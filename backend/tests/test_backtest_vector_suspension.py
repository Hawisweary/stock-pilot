"""run_momentum_backtest_polars 停牌处理测试(不联网、不读真实库)

场景:持仓股 600001 中途停牌几天,停牌期间它的因子分已掉到最低(策略想卖)。
预期:
- 不崩(原先调仓卖出时 available[code] 直接 KeyError)
- 停牌日不卖出,继续持有;复牌后的第一个调仓日才卖
- 停牌期间持仓按最近收盘价估值,净值不凭空下跌(原先按 0 元计)

两种停牌表现都覆盖:当天整行缺失;当天有行但成交量为 0(部分数据源用前收盘价补停牌日)。
"""
from __future__ import annotations

import sqlite3
from datetime import date, timedelta

import pytest

pytest.importorskip("polars")

from services import backtest_vector  # noqa: E402

DAYS = 60
LOOKBACK = 5
TOP_N = 2
N_DATES = 60
PRICE = 10.0  # 所有股票价格恒定、无交易费用 → 正确实现下净值应恒为 10 万

SUSPENDED = "600001"
CODES = {
    SUSPENDED: "停牌股",
    "600002": "持有股A",
    "600003": "备选股B",
    "600004": "备选股C",
    "600005": "备选股D",
}
BASE_SCORE = {"600002": 90.0, "600003": 80.0, "600004": 70.0, "600005": 60.0}

# 回测区间内(切片后)的下标:6 号调仓买入停牌股,9~15 停牌,16 复牌
SUSP_START, SUSP_END = 9, 15


def _trade_dates() -> list[str]:
    """截至今天的最近 N_DATES 个工作日(落在函数内部按 date.today() 算的取数窗口内)。"""
    out: list[str] = []
    d = date.today()
    while len(out) < N_DATES:
        if d.weekday() < 5:
            out.append(d.strftime("%Y-%m-%d"))
        d -= timedelta(days=1)
    return sorted(out)


def _setup(tmp_path, monkeypatch, mode: str):
    dates = _trade_dates()
    # 与被测函数同样的切片规则,算出回测区间在全量日期里的起点
    offset = max(0, len(dates) - 1 - int(DAYS * 0.65))
    susp_dates = set(dates[offset + SUSP_START: offset + SUSP_END + 1])
    resume_idx = offset + SUSP_END + 1

    db_path = tmp_path / "vector_suspension.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE stocks (id INTEGER PRIMARY KEY, code TEXT, name TEXT, is_active INTEGER DEFAULT 1);
        CREATE TABLE stock_daily_quotes (
            stock_id INTEGER, trade_date TEXT, close REAL, volume REAL
        );
        """
    )
    for i, (code, name) in enumerate(CODES.items(), start=1):
        conn.execute("INSERT INTO stocks (id, code, name, is_active) VALUES (?, ?, ?, 1)", (i, code, name))
        for dt in dates:
            if code == SUSPENDED and dt in susp_dates:
                if mode == "missing":
                    continue  # 停牌日整行缺失
                conn.execute(
                    "INSERT INTO stock_daily_quotes VALUES (?, ?, ?, 0)", (i, dt, PRICE)
                )  # 停牌日用前收盘价补行,成交量 0
                continue
            conn.execute("INSERT INTO stock_daily_quotes VALUES (?, ?, ?, 100000)", (i, dt, PRICE))
    conn.commit()
    conn.close()

    # 因子分:停牌股复牌前最高、复牌后最低;停牌日没有因子分(和真实因子只在有行情日计算一致)
    factor_snap: dict[str, dict[str, float]] = {}
    for code in CODES:
        for idx, dt in enumerate(dates):
            if code == SUSPENDED:
                if dt in susp_dates:
                    continue
                score = 100.0 if idx < resume_idx else 1.0
            else:
                score = BASE_SCORE[code]
            factor_snap.setdefault(code, {})[dt] = score

    monkeypatch.setattr(backtest_vector, "DB_PATH", str(db_path))
    monkeypatch.setattr(
        backtest_vector,
        "precompute_price_factors",
        lambda start_str, end_str, lookback=20: (list(dates), factor_snap),
    )

    # calc_metrics 只回传最近 20 笔交易,这里截获完整的逐日净值和交易记录再交回原函数
    from services import price_backtest

    captured: dict = {}
    orig_calc = price_backtest.calc_metrics

    def _capture(daily_records, dates_, trades, *args, **kwargs):
        captured["daily_records"] = list(daily_records)
        captured["trades"] = list(trades)
        return orig_calc(daily_records, dates_, trades, *args, **kwargs)

    monkeypatch.setattr(price_backtest, "calc_metrics", _capture)
    return susp_dates, dates[resume_idx], captured


@pytest.mark.parametrize("mode", ["missing", "zero_volume"])
def test_suspended_holding_not_sold_and_valued_at_last_close(tmp_path, monkeypatch, mode):
    susp_dates, resume_date, captured = _setup(tmp_path, monkeypatch, mode)

    result = backtest_vector.run_momentum_backtest_polars(days=DAYS, top_n=TOP_N, lookback=LOOKBACK)
    assert result is not None
    assert result["engine"] == "polars_vector"

    trades = captured["trades"]
    susp_trades = [t for t in trades if t["code"] == SUSPENDED]

    # 停牌前确实买入过(否则测试场景没覆盖到"持仓停牌")
    buys = [t for t in susp_trades if t["action"] == "BUY"]
    assert buys and min(t["date"] for t in buys) < min(susp_dates)

    # 停牌日没有任何该股票的交易记录
    assert not [t for t in susp_trades if t["date"] in susp_dates]

    # 复牌后才卖出,且卖在复牌当天或之后
    sells = [t for t in susp_trades if t["action"] == "SELL"]
    assert sells, "复牌后分数最低,应在调仓日卖出"
    assert min(t["date"] for t in sells) >= resume_date

    # 价格恒定、无费用 → 每天净值都应是 10 万;停牌期间不能因按 0 估值而下跌
    by_date = {r["date"]: r["value"] for r in captured["daily_records"]}
    for dt in susp_dates:
        assert by_date[dt] == pytest.approx(100000.0), f"{dt} 停牌日净值异常: {by_date[dt]}"
    assert all(v == pytest.approx(100000.0) for v in by_date.values())
    assert result["final_value"] == pytest.approx(100000.0)
    assert result["max_drawdown_pct"] == pytest.approx(0.0)
