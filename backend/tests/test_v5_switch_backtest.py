"""回测跟上 V5 开关(AFR_V5_TECH_MODE / AFR_V5_EXCLUDE):历史综合分按同一用法重算,调仓日同口径排除。"""
from __future__ import annotations

import json
import sqlite3

import pytest

from services import v5_scorer as vs
from tests.test_backtest_delisted import DELISTED, _no_beta_health, _setup  # noqa: F401

TIERS = {"fundamental": 1, "quality": 0, "industry": 0, "capital": 0, "valuation": 2,
         "technical": -2, "market_env": 0, "policy": None, "news": None, "mood": 0}
W = {"fundamental": 0.2, "quality": 0.25, "industry": 0.08, "capital": 0.1, "valuation": 0.22,
     "technical": 0.04, "market_env": 0.05, "mood": 0.01}


def _raw(t):
    return max(0.0, vs._weighted_base(t, W) - vs._shortboard_penalty(t))


def test_recompute_composite_rules():
    bd = {"tiers": TIERS, "effective_weights": W}
    stored = _raw(TIERS)
    assert vs.recompute_composite(stored, bd, "ok", "asis") == stored          # 照旧:原分
    flip = _raw(vs.composite_tiers(TIERS, "flip"))
    assert vs.recompute_composite(stored, bd, "ok", "flip") == pytest.approx(flip)
    assert flip > stored
    assert vs.recompute_composite(min(stored, 25), bd, "exclude", "flip") == pytest.approx(min(flip, 25))
    assert vs.recompute_composite(stored * 0.7, bd, "discount", "flip") == pytest.approx(flip * 0.7)
    # 该行按 drop 打的分,要 flip:无法重算,交给调用方保留原分
    assert vs.recompute_composite(40.0, {**bd, "composite_tech_mode": "drop"}, "ok", "flip") is None
    assert vs.recompute_composite(40.0, {**bd, "composite_tech_mode": "drop"}, "ok", "drop") == 40.0


def test_load_composite_snap_mode():
    from services.v5_score_query import load_composite_snap_mode

    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    c.executescript(
        """CREATE TABLE stocks (id INTEGER PRIMARY KEY, code TEXT, is_active INT);
           CREATE TABLE comprehensive_scores (stock_id INT, calc_date TEXT, composite_v5 REAL,
                                              veto_status TEXT, v5_breakdown_json TEXT);"""
    )
    c.execute("INSERT INTO stocks VALUES (1, '600001', 1), (2, '600002', 1)")
    bd = json.dumps({"tiers": TIERS, "effective_weights": W})
    c.execute("INSERT INTO comprehensive_scores VALUES (1, '2026-12-01', ?, 'ok', ?)", (_raw(TIERS), bd))
    c.execute("INSERT INTO comprehensive_scores VALUES (2, '2026-12-01', 33, 'ok', NULL)")
    snap, st = load_composite_snap_mode(c, "2026-12-01", "2026-12-01", "drop")
    assert snap["600001"]["2026-12-01"] == pytest.approx(_raw(vs.composite_tiers(TIERS, "drop")))
    assert snap["600002"]["2026-12-01"] == 33                                   # 没有明细:原分
    assert st == {"rows": 2, "recomputed": 1, "kept": 1}


def test_backtest_excluded_codes_worst_fifth():
    from services.strategy_selector import backtest_excluded_codes

    dates = [f"2026-11-{d + 1:02d}" for d in range(25)]
    quotes = {}
    for i in range(1, 11):
        amp = 0.002 * i                                                         # 编号越大越波动
        quotes[f"6000{i:02d}"] = {d: {"close": 10 * (1 + (amp if k % 2 else -amp)), "volume": 1000}
                                  for k, d in enumerate(dates)}
    bad = backtest_excluded_codes(quotes, dates, len(dates) - 1, list(quotes), {"vol"})
    assert bad == {"600009", "600010"}
    assert backtest_excluded_codes(quotes, dates, len(dates) - 1, list(quotes), set()) == set()


def _composite_engine(tmp_path, monkeypatch):
    be, window, last_day, captured = _setup(tmp_path, monkeypatch)
    snap = {DELISTED: {window[0]: 90.0}}
    monkeypatch.setattr(be, "load_score_snap_range", lambda *a, **k: snap)
    return be, captured


def test_engine_default_no_switch(tmp_path, monkeypatch):
    monkeypatch.delenv("AFR_V5_TECH_MODE", raising=False)
    monkeypatch.delenv("AFR_V5_EXCLUDE", raising=False)
    be, captured = _composite_engine(tmp_path, monkeypatch)
    r = be.run_backtest(days=40, top_n=1, strategy="composite", min_score=0, rebalance="weekly")
    assert "v5_switch" not in r
    assert any(t["code"] == DELISTED and t["action"] == "BUY" for t in captured["trades"])


def test_engine_exclude_and_tech_mode(tmp_path, monkeypatch):
    be, captured = _composite_engine(tmp_path, monkeypatch)
    monkeypatch.setenv("AFR_V5_EXCLUDE", "vol")
    monkeypatch.setenv("AFR_V5_TECH_MODE", "flip")
    seen = {}

    def fake_mode(conn, start, end, mode):
        seen["mode"] = mode
        return {DELISTED: {start: 90.0}}, {"rows": 1, "recomputed": 1, "kept": 0}

    monkeypatch.setattr(be, "load_composite_snap_mode", fake_mode)
    monkeypatch.setattr(be, "backtest_excluded_codes", lambda q, d, di, codes, kinds, **k: {DELISTED})
    r = be.run_backtest(days=40, top_n=1, strategy="composite", min_score=0, rebalance="weekly")
    assert seen["mode"] == "flip"
    assert r["v5_switch"]["tech_mode"] == "flip" and r["v5_switch"]["exclude"] == ["vol"]
    assert r["v5_switch"]["excluded_avg"] == 1
    assert not any(t["code"] == DELISTED and t["action"] == "BUY" for t in captured["trades"])
    # 别的策略不受这两个开关影响
    r2 = be.run_backtest(days=40, top_n=1, strategy="momentum", min_score=0, rebalance="weekly")
    assert "v5_switch" not in r2
