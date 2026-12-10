"""P13 性能 2/3(健康检查不阻塞回测、回测接口不占事件循环)+ P16 改法 1/3(重叠标签的 IC 显著性)。"""
from __future__ import annotations

import inspect
import json

import numpy as np
import pytest

from services import beta_health as bh


@pytest.fixture
def fresh_health(tmp_path, monkeypatch):
    path = tmp_path / "cache" / "beta_health.json"
    monkeypatch.setattr(bh, "_cache_path", lambda: str(path))
    monkeypatch.setattr(bh, "_health_cache", {"data": None, "ts": 0.0})
    kicked = []
    monkeypatch.setattr(bh, "_kick_refresh", lambda: kicked.append(1))
    monkeypatch.setattr(bh, "_compute_beta_health", lambda: pytest.fail("不应同步算健康检查"))
    return path, kicked


HEALTH = {"latest_score_date": "2026-12-08", "latest_quote_date": "2026-12-08", "universe_size": 5000,
          "score_history_days": 100, "factor_history_days": 90,
          "issues": [{"level": "warn", "module": "x", "msg": "某警告"}, {"level": "info", "module": "y", "msg": "说明"}]}


def test_attach_meta_no_cache_does_not_block(fresh_health, monkeypatch):
    _, kicked = fresh_health
    monkeypatch.setattr(bh, "latest_trading_date", lambda: "2026-12-08")
    r = bh.attach_meta({"x": 1})
    assert r["meta"] == {"data_as_of": "2026-12-08", "warnings": [], "health": "pending"}
    assert kicked == [1]                                   # 后台刷新
    assert bh.attach_meta({"error": "e"}) == {"error": "e"}


def test_attach_meta_reads_file_written_by_other_process(fresh_health):
    path, kicked = fresh_health
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(HEALTH), encoding="utf-8")  # warm_cache 子进程写的
    r = bh.attach_meta({"x": 1})
    assert r["meta"]["data_as_of"] == "2026-12-08" and r["meta"]["warnings"] == ["某警告"]
    assert kicked == []                                    # 文件刚写,不过期


def test_store_writes_file(fresh_health):
    path, _ = fresh_health
    bh._store(HEALTH)
    assert json.loads(path.read_text(encoding="utf-8"))["universe_size"] == 5000
    assert bh.get_beta_health() == HEALTH


def test_health_check_skips_ic_review(monkeypatch):
    from services import upgrade_monitor as um

    called = []
    monkeypatch.setattr("services.ic_stability.is_ic_stable", lambda: called.append(1) or True)
    src = inspect.getsource(bh._compute_beta_health)
    assert "include_ic=False" in src
    sig = inspect.signature(um.get_migration_progress)
    assert sig.parameters["include_ic"].default is True


def test_backtest_routes_are_sync():
    from api import backtest, strategy

    for mod in (backtest, strategy):
        for route in mod.router.routes:
            assert not inspect.iscoroutinefunction(route.endpoint), route.path


def _overlap_ics(rng, n=200, h=20):
    """独立日噪声做 h 日滚动和:相邻两天共享 h−1 天,模拟重叠标签下真实 IC 为 0 的 IC 序列。"""
    e = rng.standard_normal(n + h)
    return np.convolve(e, np.ones(h), "valid")[:n] * 0.01


def test_nw_t_controls_overlap_false_positives():
    from services.ic_engine import ic_significance

    rng = np.random.default_rng(7)
    naive_rej = nw_rej = 0
    sims = 300
    for _ in range(sims):
        x = _overlap_ics(rng)
        t_naive = x.mean() / (x.std(ddof=1) / np.sqrt(len(x)))
        naive_rej += abs(t_naive) > 1.96
        nw_rej += abs(ic_significance(list(x), 20)["nw_t"]) > 1.96
    assert naive_rej / sims > 0.4                          # 按天 t:名义 5%,实际远高
    assert nw_rej / sims < naive_rej / sims / 2.5          # NW 明显压下来(小样本仍偏高)


def test_ic_significance_fields_and_small_sample():
    from services.ic_engine import ic_significance

    s = ic_significance([0.05] * 5, 20)
    assert s["nw_t"] is None and s["n_eff"] == 0.2 and s["significant"] is False and s["sample_ok"] is False
    rng = np.random.default_rng(1)
    x = list(0.05 + 0.01 * rng.standard_normal(400))
    s = ic_significance(x, 20)
    assert s["n_eff"] == 20.0 and s["nonoverlap_n"] == 20 and s["significant"] is True


def test_ic_ttest_overlap_aware():
    from services.factor_metrics import ic_ttest

    rng = np.random.default_rng(3)
    x = list(_overlap_ics(rng) + 0.002)
    r1, r20 = ic_ttest(x), ic_ttest(x, forward_days=20)
    assert r1["method"] == "naive" and r20["method"] == "newey_west(lag=19)"
    assert r20["t_stat_naive"] == r1["t_stat"]
    assert abs(r20["t_stat"]) < abs(r1["t_stat"])
    assert ic_ttest([0.05] * 5, forward_days=20)["p_value"] is None  # 样本不足不给 p
