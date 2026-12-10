"""P13:滚动回测各窗口区间不同;walk-forward 训练窗截止在测试窗之前(样本外)。"""
from services import backtest_engine as be


def _dv(n):
    return [{"date": f"d{i:03d}", "value": 100 + i} for i in range(n)]


def test_rolling_segments_distinct_periods():
    segs = be.rolling_segments(_dv(60 + 20 * 7 + 1), window=60, step=20, max_windows=8)
    assert len(segs) == 8
    assert len({s["period"] for s in segs}) == 8
    assert segs[0]["period"] == "d000~d060" and segs[1]["period"] == "d020~d080" and segs[-1]["period"] == "d140~d200"
    assert segs[0]["return_pct"] == round((160 / 100 - 1) * 100, 2)
    assert len(be.rolling_segments(_dv(101), 60, 20)) == 3 and len(be.rolling_segments(_dv(100), 60, 20)) == 2          # 不够长就少几个窗口


def test_rolling_runs_one_backtest(monkeypatch):
    calls = []

    def fake(**k):
        calls.append(k)
        return {"daily_values": _dv(k["days"]), "max_drawdown_pct": -7.5}

    monkeypatch.setattr(be, "run_backtest", fake)
    monkeypatch.setattr("services.beta_health.attach_meta", lambda d: d)
    r = be.run_rolling_backtest(window=60, step=20)
    assert len(calls) == 1 and calls[0]["days"] == 60 + 20 * 7 + 1
    assert r["windows"] == 8 and r["max_drawdown"] == -7.5


def test_walk_forward_train_ends_before_test(monkeypatch):
    seen = {}
    monkeypatch.setattr(be, "_recent_trade_dates", lambda n: [f"2026-12-{i:02d}" for i in range(1, n + 1)])

    def scan(days, strategy, end_date):
        seen["scan"] = (days, end_date)
        return {"best": {"top_n": 3, "min_score": 55}, "results": []}

    def bt(**k):
        seen["test"] = k
        return {"daily_values": [{"date": "2026-12-02"}, {"date": "2026-12-21"}], "total_return_pct": 1.0}

    monkeypatch.setattr(be, "run_parameter_scan", scan)
    monkeypatch.setattr(be, "run_backtest", bt)
    monkeypatch.setattr("services.beta_health.attach_meta", lambda d: d)
    r = be.run_walk_forward(train_days=60, test_days=20)
    assert seen["scan"] == (60, "2026-12-01")                       # 训练截至测试窗前一个交易日
    assert seen["test"]["days"] == 20 and "end_date" not in seen["test"]
    assert r["train_end"] == "2026-12-01" and r["test_period"] == "2026-12-02~2026-12-21"
    assert seen["test"]["top_n"] == 3 and seen["test"]["min_score"] == 55


def test_walk_forward_adds_warmup_for_momentum(monkeypatch):
    seen = {}
    monkeypatch.setattr(be, "_recent_trade_dates", lambda n: [f"d{i:02d}" for i in range(n)])
    monkeypatch.setattr(be, "run_parameter_scan", lambda **k: {"best": {"top_n": 3, "min_score": 45}, "results": []})

    def bt(**k):
        seen["days"] = k["days"]
        vals = [100.0] * 20 + [100.0 + i for i in range(20)]      # 预热 20 天空仓,之后才有涨跌
        return {"daily_values": [{"date": f"t{i:02d}", "value": v} for i, v in enumerate(vals)], "total_return_pct": 19.0}

    monkeypatch.setattr(be, "run_backtest", bt)
    monkeypatch.setattr("services.beta_health.attach_meta", lambda d: d)
    r = be.run_walk_forward(train_days=60, test_days=20, strategy="momentum")
    assert seen["days"] == 40 and r["test_period"] == "t20~t39" and r["test_return_pct"] == 19.0
    assert be.warmup_days("composite") == 0 and be.warmup_days("dividend_defensive") == 60
