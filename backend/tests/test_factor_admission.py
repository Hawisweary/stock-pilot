"""因子准入:造几种已知答案的因子,判定要对得上。"""
import numpy as np
import pandas as pd
import pytest

from services import factor_admission as fa


@pytest.fixture(scope="module")
def world():
    rng = np.random.default_rng(1)
    d = pd.date_range("2020-01-01", periods=160).strftime("%Y-%m-%d")
    c = [f"{i:06d}" for i in range(600)]
    f = lambda: pd.DataFrame(rng.standard_normal((len(d), len(c))), d, c)  # noqa: E731
    a, b, size, noise = f(), f(), f(), f()
    fwd = 0.08 * a - 0.06 * b + 0.05 * size + f()
    return {"强": a, "强的影子": a + 0.3 * f(), "反向": b, "噪声": noise, "市值影子": size + 0.9 * f(),
            "半像没增量": a * 0.9 + 1.2 * f()}, fwd, size, list(d[:110]), list(d[110:])


def test_verdicts(world):
    p, fwd, size, tr, va = world
    r = fa.judge(p, fwd, tr, va, 0, size=size)
    assert r["强"]["verdict"] == "收下" and r["强"]["direction"] == 1
    assert r["反向"]["verdict"] == "收下" and r["反向"]["direction"] == -1
    assert r["强的影子"]["verdict"] == "重复" and r["强的影子"]["nearest"] == "强"
    assert r["噪声"]["verdict"] == "没用"
    assert r["市值影子"]["verdict"] == "没增量"                       # 单独看有用,去掉市值就没了
    assert r["半像没增量"]["verdict"] == "没增量" and 0.5 < r["半像没增量"]["nearest_corr"] < 0.7
    assert list(r)[0] == "强"                                          # 从最强的开始评


def test_future_leak_is_flagged(world):
    p, fwd, _, tr, va = world
    assert fa.judge({"偷看": fwd + p["噪声"]}, fwd, tr, va, 0)["偷看"]["verdict"] == "可疑"


def test_valid_must_confirm(world):
    p, fwd, _, tr, va = world
    x = p["强"].copy()
    x.loc[va] = -x.loc[va]
    assert fa.judge({"翻脸": x}, fwd, tr, va, 0)["翻脸"]["verdict"] == "没用"


def test_new_factor_against_library(world):
    p, fwd, size, tr, va = world
    r = fa.judge({"新": -p["强的影子"]}, fwd, tr, va, 0, size=size, admitted={"强": p["强"]})["新"]
    assert r["verdict"] == "重复" and r["nearest_corr"] < -0.7         # 只是反过来写,也算重复


def test_thin_factor_not_judged(world):
    p, fwd, _, tr, va = world
    assert fa.judge({"少": p["强"].iloc[:, :100]}, fwd, tr, va, 0)["少"]["verdict"] == "数据不够"


def test_effective_count():
    assert fa.effective_count(pd.DataFrame(np.eye(4))) == pytest.approx(4)
    assert fa.effective_count(pd.DataFrame(np.ones((4, 4)))) == pytest.approx(1)


def test_profile_and_random(world):
    p, fwd, _, tr, _ = world
    r = fa.profile(p["反向"], {5: fwd, 20: fwd, 60: fwd}, tr, -1, 5)
    assert r["ic_by_horizon"][20] > 0 and r["quintile_ann_pct"][-1] > r["quintile_ann_pct"][0] and r["monotonicity"] > 0.8
    assert r["top_net_ann_pct"] < r["quintile_ann_pct"][-1]
    assert fa.random_ic_sd(p["强"].loc[tr].notna(), fwd.loc[tr], n=20) == pytest.approx(1 / np.sqrt(600 * len(tr)), rel=0.5)


def test_snapshot_matches_rule():
    import json

    from api.scores import factor_admission
    d = factor_admission()
    assert d == json.loads(fa.PATH.read_text(encoding="utf-8"))
    keep = {f["id"] for f in d["factors"] if f["verdict"] == "收下"}
    assert keep and d["periods"]["valid"][1] <= "2025-06-30"            # 没碰最终检验段
    for f in d["factors"]:
        assert f["verdict"] in fa.VERDICTS
        if f["verdict"] == "收下":
            assert min(f["t"][1], f["resid_t"][1]) > fa.T_VALID and abs(f["nearest_corr"] or 0) <= fa.SAME
        if f["verdict"] == "重复":
            assert abs(f["nearest_corr"]) >= fa.SAME and f["nearest"] in keep
