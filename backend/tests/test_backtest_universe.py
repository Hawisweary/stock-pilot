"""P10:回测股票池按指数当时的成分(临时库 + 打桩成分表)。"""
from __future__ import annotations

import pandas as pd
import pytest

from services.backtest_universe import Membership, load_membership, normalize_universe
from tests.test_backtest_delisted import ACTIVE, DAYS, DELISTED, _no_beta_health, _setup  # noqa: F401


def test_membership_uses_latest_period_on_or_before_day():
    m = Membership({"2026-06-30": frozenset({"A", "B"}), "2026-07-31": frozenset({"B", "C"})})
    assert m.members("2026-06-29") == frozenset()
    assert m.members("2026-06-30") == {"A", "B"} and m.members("2026-07-15") == {"A", "B"}
    assert m.members("2026-07-31") == {"B", "C"} and m.members("2026-12-01") == {"B", "C"}
    assert normalize_universe("CSI500") == "csi500" and normalize_universe("x") == "all" and normalize_universe(None) == "all"


def test_load_membership_reads_index_weight(monkeypatch):
    rows = [(pd.Timestamp("2026-05-29"), "600010.SH"), (pd.Timestamp("2026-05-29"), "600011.SH"),
            (pd.Timestamp("2026-06-30"), "600011.SH")]

    class Lib:
        def has_symbol(self, s):
            return s == "index_weight"

        def read(self, s, date_range=None, query_builder=None):
            class R:
                data = pd.DataFrame({"index_code": "000905.SH", "weight": 1.0},
                                    index=pd.MultiIndex.from_tuples(rows, names=["trade_date", "ts_code"]))
            return R()

    m = load_membership("csi500", "2026-06-15", "2026-07-10", lib=Lib())
    assert m.periods == ["2026-05-29", "2026-06-30"]
    assert m.members("2026-06-15") == {"600010", "600011"} and m.members("2026-07-01") == {"600011"}


def test_backtest_only_picks_point_in_time_members(tmp_path, monkeypatch):
    """退市股分最高;它只在窗口前半段是成分。之后不能再买它,只能买成分里的 600010。"""
    from services import backtest_universe as bu

    engine, window, last_day, captured = _setup(tmp_path, monkeypatch)
    switch = window[10]
    periods = {"2000-01-01": frozenset({DELISTED, ACTIVE[0]}), switch: frozenset({ACTIVE[0]})}
    monkeypatch.setattr(bu, "load_membership", lambda *a, **k: Membership(periods))
    r = engine.run_backtest(days=DAYS, top_n=1, lookback=5, strategy="momentum", rebalance="daily",
                            apply_costs=False, apply_slippage_cost=False, universe="csi300")
    assert "error" not in r, r.get("error")
    buys = [t for t in captured["trades"] if t["action"] == "BUY"]
    assert all(t["code"] in (DELISTED, ACTIVE[0]) for t in buys)            # 600011 从来不是成分
    assert not [t for t in buys if t["code"] == DELISTED and t["date"] > switch]
    assert any(t["code"] == ACTIVE[0] for t in buys)
    assert r["universe"] == "csi300"


def test_equal_benchmark_uses_members_on_first_day(tmp_path, monkeypatch):
    """期初三只都是成分、之后只剩一只:基准仍按期初三只等权买入持有(−26.67%),名字标成分等权。"""
    from services import backtest_universe as bu

    engine, window, last_day, captured = _setup(tmp_path, monkeypatch)
    periods = {"2000-01-01": frozenset({DELISTED, *ACTIVE}), window[5]: frozenset({ACTIVE[0]})}
    monkeypatch.setattr(bu, "load_membership", lambda *a, **k: Membership(periods))
    r = engine.run_backtest(days=DAYS, top_n=1, lookback=5, strategy="momentum", rebalance="daily",
                            apply_costs=False, apply_slippage_cost=False, universe="csi800")
    assert r["benchmark"]["return_pct"] == pytest.approx(-26.67, abs=0.01)
    assert r["benchmark"]["name"].startswith("中证800成分等权")


def test_backtest_errors_without_membership_data(tmp_path, monkeypatch):
    from services import backtest_universe as bu

    engine, *_ = _setup(tmp_path, monkeypatch)
    monkeypatch.setattr(bu, "load_membership", lambda *a, **k: Membership({}))
    r = engine.run_backtest(days=DAYS, top_n=1, lookback=5, strategy="momentum", universe="csi500")
    assert "中证500" in r["error"]


def test_universe_all_unchanged(tmp_path, monkeypatch):
    engine, *_ = _setup(tmp_path, monkeypatch)
    kw = dict(days=DAYS, top_n=1, lookback=5, strategy="momentum", rebalance="daily",
              apply_costs=False, apply_slippage_cost=False)
    a = engine.run_backtest(**kw)
    b = engine.run_backtest(**kw, universe="all")
    assert a["total_return_pct"] == b["total_return_pct"] and a["benchmark"] == b["benchmark"]
