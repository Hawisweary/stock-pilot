"""反转策略回测:口径和模拟盘 _select_reversal 一致,只用信号日已知的数据。"""
import sqlite3

import services.strategy_selector as ss

DATES = [f"2026-06-{d:02d}" for d in range(1, 31)]


def _series(daily_pct: float, dates=DATES, split_on: str | None = None, with_chg=True):
    out, px = {}, 100.0
    for d in dates:
        px *= 1 + daily_pct / 100
        if d == split_on:
            px /= 2  # 除权:价格腰斩,涨跌幅不变
        out[d] = {"close": px, **({"change_pct": daily_pct} if with_chg else {})}
    return out


def _scores(quotes, snap, min_score=0.0, di=29):
    return ss.compute_backtest_day_scores(
        strategy="reversal", quotes=quotes, dates=DATES, di=di, dt=DATES[di],
        available={c: 1.0 for c in quotes}, min_score=min_score, eligible_snap=snap)


def test_score_is_20_bar_drop_and_survives_split_and_suspension():
    want = round((1 - 0.99 ** 20) * 100, 4)
    assert abs(ss.reversal_backtest_score(_series(-1), DATES, 29) - want) < 1e-3
    assert abs(ss.reversal_backtest_score(_series(-1, with_chg=False), DATES, 29) - want) < 1e-3
    assert abs(ss.reversal_backtest_score(_series(-1, split_on=DATES[25]), DATES, 29) - want) < 1e-3
    gone = [d for d in DATES if d not in DATES[15:20]]  # 停 5 天:往前多取,仍是 20 根
    assert abs(ss.reversal_backtest_score(_series(-1, dates=gone), DATES, 29) - want) < 1e-3
    assert ss.reversal_backtest_score(_series(-1), DATES, 19) is None  # 只有 20 根,不够算


def test_ranks_biggest_drop_and_needs_known_quality():
    q = {"A": _series(-1), "B": _series(-0.5), "UP": _series(1), "BAD": _series(-2), "LATE": _series(-2)}
    ok = {DATES[0]: 1.0}
    snap = {"A": ok, "B": ok, "UP": ok, "BAD": {DATES[0]: 1.0, DATES[20]: 0.0}, "LATE": {"2026-07-05": 1.0}}
    out = _scores(q, snap)
    assert sorted(out, key=lambda c: -out[c]) == ["A", "B"]  # 涨的、后来被排除的、当时还没评分的都不选
    assert list(_scores(q, snap, min_score=15)) == ["A"]     # 最低分 = 至少跌了百分之几
    assert _scores(q, {}) == {}


def test_below_one_yuan_uses_raw_price():
    q = {"LOW": _series(-1), "SPLIT": _series(-1), "OK": _series(-1)}
    for s, px, k in (("LOW", 0.9, 1.0), ("SPLIT", 0.9, 0.1), ("OK", 5.0, 1.0)):   # SPLIT:复权价 0.9,真实价 9 元
        q[s][DATES[29]].update(close=px, adj_ratio=k)
    ok = {DATES[0]: 1.0}
    assert set(_scores(q, {c: ok for c in q})) == {"SPLIT", "OK"}


def test_eligible_snap_skips_half_rows():
    conn = sqlite3.connect(":memory:")
    conn.executescript(
        "CREATE TABLE stocks(id INTEGER, code TEXT);"
        "CREATE TABLE comprehensive_scores(stock_id INTEGER, calc_date TEXT, quality_score REAL, veto_status TEXT);"
        "INSERT INTO stocks VALUES (1,'A'),(2,'B'),(3,'C');"
        "INSERT INTO comprehensive_scores VALUES (1,'2026-06-01',40,''),(1,'2026-06-02',NULL,NULL),"
        "(2,'2026-06-01',90,'exclude'),(3,'2026-06-01',39.9,NULL);")
    snap = ss.load_reversal_eligible_snap(conn, "2026-06-01", "2026-06-30")
    assert snap == {"A": {"2026-06-01": 1.0}, "B": {"2026-06-01": 0.0}, "C": {"2026-06-01": 0.0}}


def test_warmup_and_scan_grid(monkeypatch):
    from services import backtest_engine as be

    assert be.warmup_days("reversal") == 20
    seen = []
    monkeypatch.setattr(be, "run_backtest", lambda **k: seen.append(k["min_score"]) or {"error": "x"})
    be.run_parameter_scan(strategy="reversal", top_n_list=[5])
    assert seen == [0, 10, 20, 30]
