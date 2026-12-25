"""美股多因子合成(D1 第三批):有真信号学得到、纯噪声不收下、标签不越界、成本和换手算对。"""
import numpy as np
import pandas as pd
import pytest

from scripts import us_composite_study as s
from services import us_factors as uf


def _world(strength: float, seed=1, n=320):
    """每只股票有一个慢变的特征 a,下一段收益 = strength × a + 噪声。"""
    rng, days = np.random.default_rng(seed), pd.bdate_range("2015-01-01", "2021-12-31")
    codes = [f"S{i:03d}" for i in range(n)]
    a = np.repeat(rng.normal(size=(len(days) // 60 + 1, n)), 60, axis=0)[: len(days)]
    r = strength * np.vstack([np.zeros((2, n)), a[:-2]]) + rng.normal(0, 0.015, a.shape)
    close = pd.DataFrame(100 * np.exp(np.cumsum(r, axis=0)), days, codes)
    p = uf.Panel(close, close * 1e6, pd.DataFrame(True, days, codes))
    pool = uf.pool(p).loc["2016-01-01":]
    feats = {"a": pd.DataFrame(a, days, codes), **{f"z{i}": pd.DataFrame(rng.normal(size=a.shape), days, codes) for i in range(4)}}
    ranks = {k: s.pct(v.reindex(index=pool.index), pool) for k, v in feats.items()}
    st = pool.stack()
    ix = st[st].index
    di, ci = pool.index.get_indexer(ix.get_level_values(0)), pool.columns.get_indexer(ix.get_level_values(1))
    x = np.stack([v.to_numpy()[di, ci] for v in ranks.values()], axis=1)
    return p, pool, x, ix, list(ranks)


V = {"岭": ("ridge", "all"), "树": ("lgb", "all")}


@pytest.mark.parametrize("strength,found", [(0.0008, True), (0.0, False)])
def test_finds_real_signal_not_noise(strength, found, monkeypatch):
    monkeypatch.setattr(s, "SEEDS", (7,))
    monkeypatch.setitem(s.LGB, "num_threads", 2)
    p, pool, x, ix, cols = _world(strength)
    pr, info = s.rolling(p, pool, x, ix, cols, {"all": list(range(len(cols)))}, V, log=lambda *a, **k: None)
    assert {i["year"] for i in info} == {2019, 2020, 2021}
    for i in info:
        assert i["last_label_day"] < f"{i['year'] - 1}-12-05"                      # 标签的卖出日都在预测年之前
    spec = {"periods": {"train": ["2019-01-01", "2020-06-30"], "valid": ["2020-07-01", "2021-12-31"]}}
    seg = s.ad.signal_days(p.close.index, spec)
    fwd = uf.forward_returns(p, 20).reindex(index=pool.index).where(pool)
    res = s.judge(pr, fwd, seg, uf.size_proxy(p).reindex(index=pool.index))
    for k, r in res.items():
        assert (r["verdict"] == "收下") is found, (k, r["verdict"], r["train"], r["valid"])
    if found:
        assert all(i["top"][0] == "a" for i in info)
        assert res["岭"]["train"]["ic"] > 0.1


def test_predictions_do_not_see_future():
    """把 2020 年以后的行情改掉,2020 年用的模型不变,2019 年的预测也不变。"""
    p, pool, x, ix, cols = _world(0.0008, n=60)
    c = p.close.copy()
    c.loc["2020-01-01":] = c.loc["2020-01-01":].to_numpy()[::-1]
    q = uf.Panel(c, p.amount, p.member)
    g, v = {"all": list(range(len(cols)))}, {"岭": V["岭"]}
    a, _ = s.rolling(p, pool, x, ix, cols, g, v, log=lambda *a, **k: None)
    b, _ = s.rolling(q, pool, x, ix, cols, g, v, log=lambda *a, **k: None)
    pd.testing.assert_frame_equal(a["岭"].loc[:"2020-12-31"], b["岭"].loc[:"2020-12-31"])
    assert not a["岭"].loc["2021"].equals(b["岭"].loc["2021"])


def test_quintile_cost_and_turnover():
    d, c = pd.bdate_range("2020-01-01", periods=6), list("ABCDEFGHIJ")
    sig = pd.DataFrame([range(10)] * 4 + [list(range(10))[::-1]] * 2, d, c, dtype=float)
    fwd = pd.DataFrame([[0.0] * 8 + [0.1, 0.1]] * 6, d, c)
    q = s.quintile(sig, fwd, list(d), back=4)
    assert q["gross"].iloc[0] == pytest.approx(0.1 - 0.02) and q["gross"].iloc[4] == pytest.approx(-0.02)
    assert q["turnover"].iloc[4] == 1.0 and q["net"].iloc[4] == pytest.approx(-0.02 - 0.002)


def test_theme_score_directions():
    d, c = pd.to_datetime(["2020-01-02"]), ["好", "差"]
    r = {k.lstrip("-"): pd.DataFrame([[0.5, -0.5] if k[0] != "-" else [-0.5, 0.5]], d, c) for ks in s.THEMES.values() for k in ks}
    assert s.theme_score(r).iloc[0].tolist() == [0.5, -0.5]
    r = {k: v if k in ("UF01", "US03", "US01") else v * np.nan for k, v in r.items()}
    assert s.theme_score(r).isna().all().all()                                    # 有数的大类太少,不给分
