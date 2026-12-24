"""D14 行业 / 风格限制实验:限制真的守住,能不换就不换,去风格后和其他风格无关。"""
import numpy as np
import pandas as pd

from scripts import exposure_study as x


def _day(seed=0, n=600):
    rng = np.random.default_rng(seed)
    mom = rng.normal(size=n)
    d = pd.DataFrame({"mom": mom, "vol": 0.7 * mom + rng.normal(size=n) * 0.7, "size": rng.normal(size=n)}, index=[f"{i:06d}" for i in range(n)])
    d["industry"] = np.where(mom > 1.2, "热门", rng.choice(["a", "b", "c", "d"], n))
    return d


S = ["mom", "vol", "size"]


def test_no_limit_is_plain_top_n():
    d = _day()
    assert list(x.choose(d, "mom", 1, {}, 15, S)) == list(d["mom"].sort_values(ascending=False).index[:15])


def test_industry_cap():
    d = _day()
    p = d.loc[x.choose(d, "mom", 1, {"per_ind": 3}, 15, S)]
    assert len(p) == 15 and p["industry"].value_counts().max() == 3
    best = d.sort_values("mom", ascending=False)                              # 每个行业里都是排名最靠前的
    assert set(p[p["industry"] == "热门"].index) == set(best[best["industry"] == "热门"].index[:3])


def test_style_limit_holds_and_keeps_signal():
    d = _day()
    free, p = d.loc[x.choose(d, "mom", 1, {}, 15, S)], d.loc[x.choose(d, "mom", 1, {"style": 0.5}, 15, S)]
    dev = (p[["vol", "size"]].mean() - d[["vol", "size"]].mean()).abs()
    assert abs(free["vol"].mean() - d["vol"].mean()) > 1 and dev.max() < 0.56 and p["mom"].mean() > 1
    both = d.loc[x.choose(d, "mom", 1, {"style": 0.5, "per_ind": 3}, 15, S)]
    assert both["industry"].value_counts().max() <= 3 and both.index.is_unique and len(both) == 15


def test_sign_and_neutral():
    d = _day()
    assert d.loc[x.choose(d, "mom", -1, {"per_ind": 5}, 15, S), "mom"].max() < -0.5
    r = x.neutral(d["mom"].to_numpy(), d[["vol", "size"]].to_numpy(), d["industry"].to_numpy())
    assert abs(np.corrcoef(r, d["vol"])[0, 1]) < 1e-10 and abs(r[(d["industry"] == "a").to_numpy()].mean()) < 1e-10
