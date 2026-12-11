"""/api/global/series:白名单、缓存、取数失败退回旧缓存。不连网(打桩 fetch_index_series)。"""
from fastapi import FastAPI
from fastapi.testclient import TestClient

import api.global_markets as gm
import services.global_markets as svc


def _client():
    app = FastAPI()
    app.include_router(gm.router)
    return TestClient(app)


def test_series_whitelist_and_cache(monkeypatch):
    gm._SERIES_CACHE.clear()
    calls = []

    def fake(tickers, days=260):
        calls.append(list(tickers))
        return {"as_of": "2026-12-10", "series": {t: [{"date": "2026-12-10", "close": 1.0}] for t in tickers}}

    monkeypatch.setattr(svc, "fetch_index_series", fake)
    c = _client()
    r = c.get("/api/global/series", params={"tickers": "^GSPC,^VIX,EVIL;rm,AAPL"}).json()
    assert sorted(r["series"]) == ["^GSPC", "^VIX"]  # 白名单外的丢掉
    c.get("/api/global/series", params={"tickers": "^VIX,^GSPC"})  # 顺序不同也命中缓存
    assert len(calls) == 1


def test_series_empty_and_failure(monkeypatch):
    gm._SERIES_CACHE.clear()
    c = _client()
    assert c.get("/api/global/series", params={"tickers": "AAPL"}).json()["series"] == {}

    monkeypatch.setattr(svc, "fetch_index_series", lambda t, days=260: {"as_of": "x", "series": {"^GSPC": [{"date": "x", "close": 2.0}]}})
    ok = c.get("/api/global/series", params={"tickers": "^GSPC"}).json()
    gm._SERIES_CACHE["^GSPC"] = (0.0, ok)  # 让缓存过期

    def boom(t, days=260):
        raise RuntimeError("yfinance down")

    monkeypatch.setattr(svc, "fetch_index_series", boom)
    r = c.get("/api/global/series", params={"tickers": "^GSPC"}).json()
    assert r["series"]["^GSPC"][0]["close"] == 2.0  # 退回旧缓存
