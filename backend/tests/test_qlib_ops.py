"""自定义算子:和 research_clean 结果相同、股票池外为空、行业太小为空、改未来不影响过去、可嵌套。不联网。"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

pytest.importorskip("qlib")

from services import qlib_bridge as qb  # noqa: E402
from services import qlib_ops as qo  # noqa: E402
from services import research_clean as rc  # noqa: E402

N, T, CUT = 60, 30, 22
DAYS = pd.bdate_range("2024-01-01", periods=T)
CODES = [f"SH{600000 + i}" for i in range(N)]


def _data(seed=3):
    rng = np.random.default_rng(seed)
    close = 10 * np.cumprod(1 + rng.normal(0, 0.02, (T, N)), axis=0)
    close[5:8, 7] = np.nan                                                     # 停牌
    pool = np.ones((T, N))
    pool[:, 3], pool[10:, 4] = 0, 0
    ind = np.tile(np.arange(N) % 4, (T, 1)).astype(float)
    ind[:, 56:59], ind[:, 59] = 9, -1                                          # 只有 3 只的行业;没有行业
    return {"close": close, "pool": pool, "ind": ind, "log_mv": rng.normal(23, 1, (T, N))}


def _write(root, d):
    (root / "calendars").mkdir(parents=True), (root / "instruments").mkdir()
    (root / "calendars/day.txt").write_text("\n".join(f"{x:%Y-%m-%d}" for x in DAYS) + "\n")
    (root / "instruments/all.txt").write_text("".join(f"{c}\t{DAYS[0]:%Y-%m-%d}\t{DAYS[-1]:%Y-%m-%d}\n" for c in CODES))
    for j, c in enumerate(CODES):
        f = root / "features" / c.lower()
        f.mkdir(parents=True)
        for k, v in d.items():
            np.hstack([[0], v[:, j]]).astype("<f4").tofile(f / f"{k}.day.bin")
    return str(root)


def _calc(path, fs, start=DAYS[0], codes=CODES):
    from qlib.data import D

    qb.init(path)
    r = D.features(codes, fs, start, DAYS[-1])
    return {f: r[f].unstack("instrument").reindex(index=DAYS[DAYS >= start], columns=codes) for f in fs}


@pytest.fixture(scope="module")
def base(tmp_path_factory):
    d = _data()
    return d, _write(tmp_path_factory.mktemp("q") / "cn", d)


def test_same_as_research_clean(base):
    d, path = base
    m = {k: pd.DataFrame(v.astype("float32").astype(float), index=DAYS, columns=CODES) for k, v in d.items()}
    x = m["close"] / m["close"].shift(5) - 1
    pool = rc.Pool(m["pool"] == 1, pd.DataFrame(), {})
    want = {"CSRank": rc.rank01(x.where(pool.mask)), "CSZ": rc.clean(x, pool).values,
            "Neutral": rc.clean(x, pool, m["ind"].where(m["ind"] >= 0), m["log_mv"]).values}
    got = _calc(path, [f"{k}($close/Ref($close,5)-1)" for k in want])
    for (k, w), g in zip(want.items(), got.values()):
        np.testing.assert_allclose(g.to_numpy(), w.to_numpy(), atol=2e-3, err_msg=k)
        assert g[CODES[3]].isna().all() and g[CODES[4]].iloc[10:].isna().all() and g[CODES[4]].iloc[6:9].notna().all()


def test_industry_ops_by_hand(base):
    d, path = base
    rank, mean, dev = _calc(path, ["IndRank($close)", "IndMean($close)", "$close-IndMean($close)"]).values()
    day, peers = 15, [j for j in range(56) if j % 4 == 1]
    v = d["close"][day, peers].astype("float32")
    assert mean.iloc[day, 1] == pytest.approx(v.mean(), rel=1e-5) and dev.iloc[day, 1] == pytest.approx(v[0] - v.mean(), abs=1e-4)
    assert rank.iloc[day, 1] == pytest.approx((v <= v[0]).mean())
    assert rank[CODES[56:]].isna().all().all() and mean[CODES[56:]].isna().all().all()     # 3 只的行业、没有行业的


def test_no_future_and_same_when_window_or_codes_change(base, tmp_path):
    d, path = base
    fs = ["CSRank(Mean($close,3)/$close)", "Mean(Neutral($close/Ref($close,3)-1),4)", "IndRank(CSZ($close)-Ref(CSZ($close),2))"]
    a = _calc(path, fs)
    d2 = {k: v.copy() for k, v in d.items()}
    d2["close"][CUT:] *= np.random.default_rng(1).uniform(0.5, 3, (T - CUT, N))
    d2["pool"][CUT:, :20], d2["log_mv"][CUT:] = 0, 1
    b = _calc(_write(tmp_path / "cn", d2), fs)
    part = _calc(path, fs, start=DAYS[12], codes=CODES[:2])
    for f in fs:
        pd.testing.assert_frame_equal(a[f].iloc[:CUT], b[f].iloc[:CUT])
        assert not np.allclose(a[f].iloc[CUT:], b[f].iloc[CUT:], equal_nan=True)
        pd.testing.assert_frame_equal(part[f], a[f].loc[DAYS[12]:, CODES[:2]], atol=1e-5)


def test_missing_pool_says_what_to_do(tmp_path):
    path = _write(tmp_path / "cn", {"close": _data()["close"], **{k: np.full((T, N), np.nan) for k in qo.POOL_FIELDS}})
    with pytest.raises(ValueError, match="--pool"):
        _calc(path, ["CSRank($close)"])


def test_names_match_expr_check():
    from services import expr_check as ec

    assert {o.__name__ for o in qo.OPS} == ec.CROSS_PURE | ec.CROSS_SAME
