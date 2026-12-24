"""P5 清洗流水线:每条规则、历史口径、和逐日最小二乘的等价性、不偷看未来。"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from services import research_clean as rc

D = pd.bdate_range("2024-01-01", periods=30)
R = rc.PoolRules(min_listed_days=10, amount_window=3, drop_amount_frac=0.26)      # 只有 6 只,门槛放宽到够剔 1 只


def _wide(v, codes, d=D):
    return pd.DataFrame(v, index=d[: len(v)], columns=codes, dtype=float)


def test_pool_rules_in_order():
    codes = list("ABCDEF")
    close = _wide(np.full((30, 6), 10.0), codes)
    close.loc[D[:14], "B"] = np.nan                         # B 第 15 天上市
    close.loc[D[20], "C"] = np.nan                          # C 停牌一天
    amt = _wide(np.tile([5.0, 5, 5, 5, 5, 1], (30, 1)), codes).where(close.notna())
    st = rc.st_mask(pd.DataFrame({"ts_code": ["D", "E"], "name": ["*ST丁", "戊退"], "is_st": [True, False],
                                  "start_date": [D[5], D[25]], "end_date": [D[9], pd.NaT]}), D, codes)
    p = rc.stock_pool(close, amt, st, R)
    m = p.mask
    assert not m["B"].iloc[:24].any() and m["B"].iloc[24:].all()                     # 上市满 10 天才进
    assert not m.loc[D[20], "C"] and m.loc[D[21], "C"]
    assert m["D"].iloc[4] and not m["D"].iloc[5:10].any() and m["D"].iloc[10]        # 只在当时是 ST 的那几天剔
    assert not m["E"].iloc[25:].any() and m["E"].iloc[24]
    assert not m["F"].any()                                                          # 成交额最小
    assert not m.iloc[:2].any().any()                                                # 成交额窗口没满
    assert (p.dropped.sum(axis=1) == close.notna().sum(axis=1)).all()                # 每只股票只记一个原因
    with pytest.raises(ValueError, match="历史名称"):
        rc.stock_pool(close, amt, None, R)


def test_long_suspended_old_stock_is_not_new():
    codes = list("ABCD")
    close = _wide(np.full((30, 4), 10.0), codes)
    close.loc[D[:12], "A"] = np.nan                         # 面板开头停牌的老股票
    listed = _wide(np.ones((30, 4)), codes).astype(bool)
    amt, rules = close * 1, rc.PoolRules(min_listed_days=10, amount_window=3, drop_amount_frac=0, drop_st=False)
    assert not rc.stock_pool(close, amt, None, rules).mask["A"].iloc[12:20].any()
    assert rc.stock_pool(close, amt, None, rules, listed).mask["A"].iloc[12:].all()


def test_industry_history_and_switch_day():
    mem = pd.DataFrame({"ts_code": ["A", "A", "B"], "src": "SW2021", "l1_name": ["银行", "电子", "煤炭"],
                        "in_date": [pd.NaT, D[10], D[5]], "out_date": [D[10], pd.NaT, D[20]]})
    x = rc.industry_panel(mem, D, ["A", "B", "C"])
    assert x["A"].iloc[9] == "银行" and x["A"].iloc[10] == "电子"
    assert pd.isna(x["B"].iloc[4]) and x["B"].iloc[20] == "煤炭" and pd.isna(x["B"].iloc[21]) and x["C"].isna().all()


def test_asof_uses_announce_day_and_expires():
    r = pd.DataFrame({"ts_code": "A", "end_date": pd.to_datetime(["2023-09-30", "2023-12-31", "2023-09-30"]),
                      "known_date": [D[2], D[10], D[15]], "v": [1.0, 2.0, 9.0]})
    x = rc.asof_panel(r, D, ["A", "B"], "v")["A"]
    assert x.iloc[:2].isna().all() and (x.iloc[2:10] == 1).all() and (x.iloc[10:] == 2).all()   # 旧报告期的更正不盖新一期
    y = rc.asof_panel(r, D, ["A"], "v", max_age_days=100)["A"]                      # 2023-09-30 + 100 天 = 01-08
    assert y.loc["2024-01-08"] == 1 and pd.isna(y.loc["2024-01-09"]) and y.iloc[10] == 2


def test_clip_and_scale():
    rng = np.random.default_rng(1)
    x = _wide(rng.normal(size=(5, 200)), range(200))
    x.iloc[0, 0] = 1e6
    c = rc.clip_mad(x)
    assert c.iloc[0, 0] < 6 and c.iloc[1:].equals(x.iloc[1:].clip(c.iloc[1:].min(axis=1), c.iloc[1:].max(axis=1), axis=0))
    tie = _wide(np.r_[np.zeros(150), rng.normal(size=49), 1e6][None, :], range(200))
    assert 0 < rc.clip_mad(tie).iloc[0].max() < 1e6 and rc.clip_mad(tie).iloc[0].nunique() > 10    # MAD = 0 不能全压成一个值
    z = rc.zscore(c)
    assert np.allclose(z.mean(axis=1), 0) and np.allclose(z.std(axis=1, ddof=0), 1)
    assert rc.zscore(_wide(np.ones((1, 5)), range(5))).isna().all().all()


def test_neutral_equals_dummy_regression():
    rng = np.random.default_rng(2)
    n = 400
    g, s = rng.integers(0, 31, n), rng.normal(23, 1.5, n)                            # 31 个行业,和申万一级一样多
    y = rng.normal(size=n) + 0.8 * s + g * 0.3
    y[:5], s[5:9] = np.nan, np.nan
    r = rc.neutral_row(y, g, s)
    ok = np.isfinite(y) & np.isfinite(s)
    X = np.column_stack([pd.get_dummies(g[ok]).to_numpy(float), s[ok]])
    want = y[ok] - X @ np.linalg.lstsq(X, y[ok], rcond=None)[0]
    assert np.allclose(r[ok], want, atol=1e-9) and np.isnan(r[~ok]).all()
    assert np.isnan(rc.neutral_row(y[:20], g[:20], s[:20])).all()                    # 太少:给空值,不把没中性化的当结果


def test_clean_end_to_end_no_future():
    rng = np.random.default_rng(3)
    codes = [f"{i:06d}.SZ" for i in range(120)]
    close = _wide(np.full((30, 120), 10.0), codes)
    pool = rc.stock_pool(close, _wide(rng.uniform(1, 9, (30, 120)), codes), None,
                         rc.PoolRules(min_listed_days=10, amount_window=3, drop_st=False))
    ind = pd.DataFrame(np.tile(rng.choice(["甲", "乙", "丙"], 120), (30, 1)), index=D, columns=codes)
    mv = _wide(rng.normal(23, 1, (30, 120)), codes)
    raw = mv * 2 + rng.normal(size=(30, 120))
    raw.iloc[5, 3] = np.inf
    a = rc.clean(raw, pool, ind, mv)
    v = a.values.iloc[10]
    assert abs(v.corr(mv.iloc[10].where(v.notna()))) < 1e-9 and abs(v.groupby(ind.iloc[10]).mean()).max() < 1e-9
    assert (a.values.notna() <= pool.mask).all().all() and a.report["neutral"] and a.report["rules"]["min_listed_days"] == 10
    raw2 = raw.copy()
    raw2.iloc[20:] = 99
    pd.testing.assert_frame_equal(a.values.iloc[:20], rc.clean(raw2, pool, ind, mv).values.iloc[:20])
    with pytest.raises(ValueError):
        rc.clean(raw, pool, ind)
