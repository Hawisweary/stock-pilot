"""决策 10:策略按风格配基准(services/benchmarks.py)。不联网。"""
from __future__ import annotations

import pandas as pd
import pytest

from services import benchmarks as bm
from services.strategy_registry import STRATEGIES, list_strategies

D = [d.strftime("%Y-%m-%d") for d in pd.bdate_range("2026-01-05", periods=40)]


@pytest.fixture(autouse=True)
def clean():
    bm._cache.clear()
    yield
    bm._cache.clear()


def feed(monkeypatch, total, price=None):
    calls = []

    def daily(code, start):
        calls.append(code)
        x = total if code.startswith("H") else price
        if x is None:
            raise RuntimeError("断网")
        return x[x.index >= f"{start[:4]}-{start[4:6]}-{start[6:]}"]

    monkeypatch.setattr(bm, "_daily", daily)
    return calls


def test_every_strategy_has_a_known_benchmark():
    assert all(m.benchmark in bm.BENCHMARKS for m in STRATEGIES.values())
    assert all(x["benchmark_name"] for x in list_strategies())
    got = {s: bm.for_strategy(s) for s in ("composite", "momentum", "valuation", "dividend_defensive", "index_enhance", "F009", "没有这个", None)}
    assert got == {"composite": "csi500", "momentum": "csi1000", "valuation": "csi300", "dividend_defensive": "dividend",
                   "index_enhance": "csi300", "F009": "csi500", "没有这个": "csi500", None: "csi500"}


def test_return_and_tail_from_price_index(monkeypatch):
    total = pd.Series(range(100, 138), index=D[:38], dtype=float)            # 全收益晚两天
    price = pd.Series(50.0, index=D)
    price[D[38]], price[D[39]] = 55.0, 55.0                                   # 价格指数 +10%
    calls = feed(monkeypatch, total, price)
    b, curve = bm.backtest_benchmark("csi500", D)
    assert b["name"] == "中证500" and b["return_pct"] == pytest.approx((137 * 1.1 / 100 - 1) * 100, abs=0.01)
    assert [x["date"] for x in curve] == D and curve[0]["value"] == 100_000
    bm.backtest_benchmark("csi500", D)
    assert len(calls) == 2                                                    # 第二次用缓存


def test_must_cover_the_whole_period(monkeypatch):
    s = pd.Series(100.0, index=D)
    feed(monkeypatch, s[10:], s[10:])
    assert bm.backtest_benchmark("csi300", D) == (None, [])                   # 开头盖不住:不拿后半段去比
    bm._cache.clear()
    feed(monkeypatch, s[:30], s[:30])
    assert bm.backtest_benchmark("csi300", D) == (None, [])                   # 末尾缺 10 天
    bm._cache.clear()
    feed(monkeypatch, s[:38], None)
    assert bm.backtest_benchmark("csi300", D)[0]["return_pct"] == 0           # 缺 2 天:按最后的值
    bm._cache.clear()
    feed(monkeypatch, s.drop(D[5:15]), s)
    assert bm.backtest_benchmark("csi300", D) == (None, [])                   # 中间缺一大段


def test_failure_cached_briefly_and_old_value_kept(monkeypatch):
    calls = feed(monkeypatch, None)
    assert bm.series("dividend") is None and bm.series("dividend") is None and len(calls) == 1
    s = pd.Series(100.0, index=D)
    bm._cache["dividend"] = (0.0, s)                                          # 过期,但重取失败
    assert bm.series("dividend") is s


def test_active_risk_uses_named_benchmark(monkeypatch):
    import numpy as np

    from services import portfolio_risk as pr

    days = pd.bdate_range("2026-01-05", periods=80)
    r = np.random.default_rng(0).normal(0, 0.01, 80)
    s = pd.Series(100 * np.cumprod(1 + r), index=days.strftime("%Y-%m-%d"))
    monkeypatch.setattr(bm, "series", lambda k: s if k == "csi1000" else None)
    out = pr._active_risk(pd.Series(r, index=days), "csi1000")
    assert out["benchmark"] == "中证1000" and out["tracking_error_pct"] == pytest.approx(0, abs=1e-6) and out["beta"] == 1.0
    assert "中证500" in pr._active_risk(pd.Series(r, index=days), "csi500")["error"]
