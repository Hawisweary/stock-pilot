"""V5 技术面开关(AFR_V5_TECH_MODE)和排除条件(AFR_V5_EXCLUDE):默认不改任何结果。"""
import sqlite3

import pytest

from services import strategy_selector as ss
from services import v5_scorer as vs

TIERS = {"fundamental": 1, "quality": 0, "industry": 0, "capital": 0, "valuation": 2,
         "technical": -2, "market_env": 0, "policy": None, "news": None, "mood": 0}


def test_tech_mode_default_unchanged(monkeypatch):
    monkeypatch.delenv("AFR_V5_TECH_MODE", raising=False)
    assert vs.v5_tech_mode() == "asis"
    assert vs.composite_tiers(TIERS) is TIERS


@pytest.mark.parametrize("mode,tech", [("flip", 2), ("drop", None)])
def test_tech_mode_flip_drop(monkeypatch, mode, tech):
    monkeypatch.setenv("AFR_V5_TECH_MODE", mode)
    t = vs.composite_tiers(TIERS)
    assert t["technical"] == tech and TIERS["technical"] == -2      # 原档位不被改
    base0, pen0 = vs._weighted_base(TIERS), vs._shortboard_penalty(TIERS)
    assert vs._weighted_base(t) > base0 and vs._shortboard_penalty(t) < pen0   # -2 档的短板惩罚没了
    monkeypatch.setenv("AFR_V5_TECH_MODE", "bogus")
    assert vs.v5_tech_mode() == "asis"


def _rows(n):
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    return [c.execute("SELECT ? AS stock_id, ? AS code, 'x' AS name, ? AS score", (i, f"{i:06d}", 100 - i)).fetchone()
            for i in range(1, n + 1)]


def test_exclude_default_off_and_filters(monkeypatch):
    monkeypatch.delenv("AFR_V5_EXCLUDE", raising=False)
    monkeypatch.setattr(ss, "fetch_latest_top_n", lambda conn, spec, m, n: _rows(n))
    called = []
    monkeypatch.setattr(ss, "v5_excluded_ids", lambda conn, kinds, **k: called.append(kinds) or {1, 3})
    assert [s.stock_id for s in ss._select_v5(None, "composite", 0, 3)] == [1, 2, 3] and called == []
    monkeypatch.setenv("AFR_V5_EXCLUDE", "vol, vstab ,junk")
    assert ss.v5_exclude_kinds() == {"vol", "vstab"}
    assert [s.stock_id for s in ss._select_v5(None, "composite", 0, 3)] == [2, 4, 5]
    assert [s.stock_id for s in ss._select_v5(None, "index_enhance", 0, 2)] == [2, 4]
    assert [s.stock_id for s in ss._select_v5(None, "valuation", 0, 2)] == [1, 2]   # 别的维度策略不排除


def test_excluded_ids_worst_fifth(monkeypatch):
    monkeypatch.setattr("services.live_quotes.use_live_arctic", lambda: False)
    c = sqlite3.connect(":memory:")
    c.execute("CREATE TABLE stocks (id INTEGER PRIMARY KEY, is_active INT)")
    c.execute("CREATE TABLE stock_daily_quotes (stock_id INT, trade_date TEXT, close REAL, volume REAL)")
    for sid in range(1, 11):
        c.execute("INSERT INTO stocks VALUES (?, 1)", (sid,))
        for d in range(25):
            amp = 0.002 * sid                                   # 编号越大越波动
            close = 10 * (1 + (amp if d % 2 else -amp))
            c.execute("INSERT INTO stock_daily_quotes VALUES (?,?,?,?)", (sid, f"2026-11-{d + 1:02d}", close, 1000))
    assert ss.v5_excluded_ids(c, {"vol"}) == {9, 10}
