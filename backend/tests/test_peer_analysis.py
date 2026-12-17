"""同业对比:市值相近的不够 5 家时,不能只和自己比出"100% 分位"(2026-12-16 茅台)。"""
import services.peer_analysis as pa


def _fake(caps):
    def sql(q, params=()):
        if "FROM stocks WHERE id" in q:
            return [{"id": 1, "code": "600519", "name": "甲", "industry": "食品饮料", "industry_sw": "食品饮料"}]
        if "FROM stocks s" in q:
            return [{"id": i, "code": f"{i:06d}", "name": str(i)} for i in caps if i != 1]
        if "valuation_snapshots" in q:
            return [{"pe_ttm": 10.0 + params[0], "pb": 1.0, "market_cap": caps[params[0]]}]
        if "comprehensive_scores" in q:
            return [{"composite_v5": 40.0 + params[0]}]
        return []
    return sql


def test_falls_back_to_nearest_when_band_is_empty(monkeypatch):
    caps = {1: 16000.0, **{i: 100.0 * i for i in range(2, 20)}}
    monkeypatch.setattr(pa, "execute_sql", _fake(caps))
    r = pa.build_deep_peer_analysis(1)
    assert r["peer_basis"] == "nearest" and r["peer_count"] == pa.NEAREST_PEERS
    assert r["peers"][0]["market_cap"] == 1900.0
    assert r["percentiles"]["composite_v5"] < 20


def test_no_percentiles_or_verdict_without_peers(monkeypatch):
    monkeypatch.setattr(pa, "execute_sql", _fake({1: 16000.0, 2: 10.0}))
    r = pa.build_deep_peer_analysis(1)
    assert all(v is None for v in r["percentiles"].values())
    assert r["summary"] == {"strengths": [], "weaknesses": []}


def test_uses_band_when_enough(monkeypatch):
    monkeypatch.setattr(pa, "execute_sql", _fake({1: 100.0, **{i: 100.0 + i for i in range(2, 9)}, 50: 9000.0}))
    r = pa.build_deep_peer_analysis(1)
    assert r["peer_basis"] == "band" and r["peer_count"] == 7
