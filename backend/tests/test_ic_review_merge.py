"""P16 改法 2:IC 稳定性复核按 NW t + 有效样本判、只作提醒;预设合成不再被它挡,也不再每晚跑(Harry 12/9 定)。"""
from __future__ import annotations

import inspect

from services import ic_stability as ics


def _fake_analyze(table):
    def f(fid, forward_days=20, max_dates=None):
        nw_t, n_eff = table[fid]
        return {"n_periods": int(n_eff * forward_days), "mean_ic": 0.03, "ir": 0.2,
                "significance": {"nw_t": nw_t, "n_eff": n_eff, "sample_ok": n_eff >= 10,
                                 "significant": n_eff >= 10 and nw_t is not None and abs(nw_t) >= 2}}
    return f


def test_review_rules(monkeypatch):
    seen = {}
    table = {"F010": (2.5, 12.0), "F011": (-3.1, 12.0), "F012": (1.2, 12.0), "F013": (None, 3.0)}

    def spy(fid, forward_days=20, max_dates=None):
        seen[fid] = max_dates
        return _fake_analyze(table)(fid, forward_days, max_dates)

    monkeypatch.setattr(ics, "analyze_factor_id", spy)
    r = ics.review_factor_ic()
    st = {f["factor_id"]: f["status"] for f in r["factors"]}
    assert st == {"F010": "stable", "F011": "stable", "F012": "not_significant", "F013": "insufficient_sample"}
    assert r["stable_count"] == 2 and r["insufficient_count"] == 1 and r["ic_stable_ready"] is True
    assert r["max_dates"] == 240 and set(seen.values()) == {240}          # 20 日期限 → 240 个日期
    assert ics.default_max_dates(5) == 60


def test_cached_review_pending_spawns(monkeypatch):
    spawned = []
    monkeypatch.setattr("services.factor_analysis_cache.cached_by_date",
                        lambda key, fn, allow_inprocess=True: {"pending": True})
    monkeypatch.setattr(ics, "_spawn_warm", lambda: spawned.append(1))
    assert ics.cached_ic_review()["pending"] and spawned == [1]
    assert ics.is_ic_stable() is None and spawned == [1]                  # 升级面板不触发计算


def test_preset_merge_not_gated(monkeypatch):
    import config
    from services import factor_merge_preset as fmp

    monkeypatch.setattr(config, "FACTOR_MERGE_ENABLED", True)
    monkeypatch.setattr(fmp, "cached_ic_review", lambda: {"ic_stable_ready": False})
    ran = []
    for fn in ("merge_factors_equal", "merge_factors_ic_ir", "merge_factors_rolling_optimal"):
        monkeypatch.setattr(fmp, fn, lambda ids, name, _fn=fn: ran.append(_fn) or {"factor_id": "F900"})
    r = fmp.run_preset_merges()
    assert "error" not in r and r["success_count"] == 3 and len(ran) == 3
    assert r["ic_review"] == {"ic_stable_ready": False} and "未经准入" in r["note"]


def test_nightly_no_longer_merges():
    from services import scheduler

    assert "run_preset_merges" not in inspect.getsource(scheduler)


def test_ic_review_route_sync():
    from api import system

    for route in system.router.routes:
        if route.path.endswith(("/ic-review", "/factor-merge/preset")):
            assert not inspect.iscoroutinefunction(route.endpoint)
