"""D13 因子拥挤度:分位只用过去、相关系数算法、选股、文件读写、验证统计。"""
import json

import numpy as np
import pandas as pd

from scripts import crowding_study as cs
from services import factor_crowding as fc


def _weeks(n):
    return pd.date_range("2018-01-05", periods=n, freq="7D")


def test_mean_pair_corr_matches_bruteforce():
    rng = np.random.default_rng(0)
    x = rng.normal(size=(60, 30)) + rng.normal(size=(60, 1)) * 0.7
    c = np.corrcoef(x.T)
    assert abs(fc.mean_pair_corr(x) - c[np.triu_indices(30, 1)].mean()) < 1e-9
    assert np.isnan(fc.mean_pair_corr(x[:, :10]))                     # 太少不算


def test_top_group_only_in_pool():
    row, pool = np.arange(200.0), np.ones(200, bool)
    pool[190:] = False
    row[185] = np.nan
    g = fc.top_group(row, pool)
    assert g.sum() == int(189 * fc.FRAC) and not g[190:].any() and not g[185] and g[189]
    assert not fc.top_group(row[:50], pool[:50]).any()


def test_score_uses_past_only():
    rng = np.random.default_rng(1)
    raw = pd.DataFrame(rng.normal(size=(300, 3)), index=_weeks(300), columns=list(fc.PARTS))
    a = fc.score(raw)
    raw2 = raw.copy()
    raw2.iloc[200:] += 9                                              # 改后面的数,前面的分不能变
    pd.testing.assert_frame_equal(a.iloc[:200], fc.score(raw2).iloc[:200])
    assert a["score"].iloc[: fc.MIN_WEEKS - 1].isna().all() and a["score"].iloc[fc.MIN_WEEKS:].notna().all()
    raw.iloc[-1] = 99
    assert fc.score(raw)["score"].iloc[-1] == 100


def test_week_ends():
    d = pd.DatetimeIndex(["2026-01-05", "2026-01-08", "2026-01-12", "2026-01-13"])
    assert list(fc.week_ends(d)) == [d[1], d[3]]                      # 最后一周不满也取最新一天


def test_basic_ready_day_skips_missing_last_day():
    """行情有、估值还没到的那天不能当"现在"(12/24 主机上 9 个因子因此全空)。"""
    days, codes = pd.to_datetime(["2026-12-22", "2026-12-23", "2026-12-24"]), [f"{i:06d}.SZ" for i in range(1200)]
    pb = pd.Series(2.0, index=pd.MultiIndex.from_product([days, codes]))
    assert fc.basic_ready_day(pb) == days[2]
    pb.loc[days[2]] = np.nan
    assert fc.basic_ready_day(pb) == days[1] == fc.basic_ready_day(pb.loc[days[:2]])
    pb.loc[(days[2], codes[0])] = 2.0
    assert fc.basic_ready_day(pb) == days[1]


def _panel(n_days=90, n=600):
    rng = np.random.default_rng(2)
    days, codes = pd.bdate_range("2020-01-01", periods=n_days), [f"{i:06d}.SZ" for i in range(n)]
    ret = pd.DataFrame(rng.normal(0, 0.02, (n_days, n)), index=days, columns=codes)
    ret.iloc[:, :120] += rng.normal(0, 0.02, (n_days, 1))             # 前 120 只一起动
    at = days[[70, 89]]
    turn = pd.DataFrame(1.0, index=days, columns=codes)
    turn.iloc[:, :120] = 3.0
    pb = pd.DataFrame(2.0, index=at, columns=codes)
    pb.iloc[:, :120] = 4.0
    f = pd.DataFrame(np.tile(-np.arange(n, dtype=float), (2, 1)), index=at, columns=codes)
    return {"a": f}, pd.DataFrame(True, index=at, columns=codes), ret, turn, pb


def test_measure_reads_the_right_group():
    v, pool, ret, turn, pb = _panel()
    parts, tops = fc.measure(v, pool, ret, turn, pb)
    x = parts["a"].iloc[-1]
    assert tops["a"].iloc[-1].sum() == 120 and tops["a"].iloc[-1, :120].all()
    assert abs(x["val"] - np.log(2)) < 1e-6 and abs(x["turn"] - np.log(3)) < 1e-6 and x["comove"] > 0.2


def test_file_roundtrip_and_strategy_hint(tmp_path, monkeypatch):
    monkeypatch.setattr(fc, "CACHE_PATH", str(tmp_path / "x.json"))
    assert fc.get_crowding() == {"pending": True, "factors": []} and fc.for_strategy("momentum") is None
    raw = pd.DataFrame(np.arange(360.0).reshape(120, 3), index=_weeks(120), columns=list(fc.PARTS))
    out = fc.payload({"mom20": raw, "rev20": -raw}, {})
    (tmp_path / "x.json").write_text(json.dumps(out, allow_nan=False), encoding="utf-8")
    assert [f["id"] for f in out["factors"]] == ["mom20", "rev20"] and out["factors"][0]["level"] == "拥挤"
    assert fc.for_strategy("momentum") == {"factor": "短期动量", "score": 100.0, "level": "拥挤", "as_of": out["as_of"]}
    assert fc.for_strategy("composite") is None and fc.for_strategy(None) is None


def test_strategy_factor_ids_exist():
    from services.strategy_registry import STRATEGIES

    assert set(fc.STRATEGY_FACTOR) <= set(STRATEGIES) and set(fc.STRATEGY_FACTOR.values()) <= set(fc.FACTORS)


def test_tail_test_finds_planted_effect_and_not_noise():
    rng = np.random.default_rng(3)
    ex = pd.DataFrame(rng.normal(size=(300, 4)))
    flag = pd.DataFrame((rng.random((300, 4)) < 0.2).astype(float))
    assert cs.tail_test(flag, ex, 0.1)["p"] > 0.05
    r = cs.tail_test(flag, ex - 3 * flag, 0.1)
    assert r["diff"] > 0.3 and r["p"] < 0.01


def test_forward_excess_starts_next_day():
    days = pd.bdate_range("2024-01-01", periods=30)
    c = pd.DataFrame({"A": 1.0, "B": 1.0}, index=days)
    c.loc[days[1]:, "A"] = 2.0                                        # 信号日次日才跳涨:买不到这一段
    pool = pd.DataFrame(True, index=days[:1], columns=c.columns)
    assert cs.forward_excess(c, pool, {"f": pool.assign(B=False)}).iloc[0, 0] == 0
