"""D14 风险模型和收益归因:回归能还原真值、暴露只用前一天、加总等于总赚亏、流水还原持仓、记错的成交价单列。"""
import json

import numpy as np
import pandas as pd

from services import portfolio_factor_attribution as pa
from services import risk_model as rm

KEYS = list(rm.STYLES)


def test_regress_recovers_truth_and_constraint():
    rng = np.random.default_rng(0)
    n, k = 2000, 5
    ind, cap = rng.integers(0, k - 1, n), np.exp(rng.normal(10, 1, n))           # 第 5 个行业没有股票
    S = rng.normal(size=(n, 2))
    fi = np.array([0.01, -0.02, 0.005, 0.0, 0.0])
    c = np.bincount(ind, cap, k)
    fi[:4] -= (c[:4] @ fi[:4]) / c[:4].sum()
    m, gi, gs, r2 = rm.regress(0.003 + fi[ind] + S @ [0.004, -0.001], ind, k, S, cap)
    assert abs(m - 0.003) < 1e-10 and np.allclose(gi, fi, atol=1e-10) and np.allclose(gs, [0.004, -0.001]) and r2 > 0.999
    assert abs(c @ gi) / c.sum() < 1e-12


def test_standardize():
    rng = np.random.default_rng(1)
    x, cap = rng.normal(5, 2, 500), np.exp(rng.normal(size=500))
    x[0], x[1] = 1e6, np.nan
    pool = np.ones(500, bool)
    pool[400:] = False
    z = rm.standardize(x, pool, cap)
    ok = pool & np.isfinite(x)
    assert abs(np.average(z[ok], weights=cap[ok])) < 1e-9 and abs(z[ok].std() - 1) < 1e-9 and z[1] == 0 and z[0] < 4


def test_cov_and_risk_shares():
    rng = np.random.default_rng(2)
    f = pd.DataFrame(rng.normal(0, [0.01, 0.005, 0.003], (400, 3)), columns=[rm.MKT, "银行", "size"])
    F = rm.ewma_cov(f)
    assert np.linalg.eigvalsh(F.to_numpy()).min() >= -1e-15 and 0.7 < F.iloc[0, 0] / 1e-4 < 1.3
    spec = pd.Series({"a": 4e-4, "b": 4e-4})
    X = pd.DataFrame([[1, 1, 0.5], [1, 0, -0.5]], index=["a", "b"], columns=f.columns, dtype=float)
    r = rm.decompose_risk(pd.Series({"a": 0.5, "b": 0.5}), X, F, spec)
    assert abs(sum(r["share_pct"].values()) - 100) < 0.3 and r["share_pct"]["specific"] > 50


def test_specific_var_fallback():
    rng = np.random.default_rng(3)
    s = pd.DataFrame(rng.normal(0, 0.02, (100, 60)), columns=[f"{i:06d}" for i in range(60)])
    s.iloc[:90, 0] = np.nan                                                    # 只有 10 天
    v = rm.specific_var(s, pd.Series(np.arange(60.0), index=s.columns))
    assert v.notna().all() and 2e-4 < v.iloc[0] < 7e-4


def _world(n_days=30):
    rng = np.random.default_rng(4)
    days, codes = pd.bdate_range("2026-06-01", periods=n_days), ["000001", "000002", "600000"]
    factors = pd.DataFrame(rng.normal(0, 0.01, (n_days, 3 + len(KEYS))), index=days, columns=[rm.MKT, "银行", "电子", *KEYS])
    rows, close = [], pd.DataFrame(10.0, index=days, columns=codes)
    for i, d in enumerate(days):
        for c in codes:
            e, ind = rng.normal(size=len(KEYS)), "银行" if c[0] == "0" else "电子"
            spec = rng.normal(0, 0.01)
            r = factors.at[d, rm.MKT] + factors.at[d, ind] + e @ factors.loc[d, KEYS] + spec
            rows.append({"date": d, "code": c, "industry": ind, **dict(zip(KEYS, e)), "ret": r, "spec": spec})
            if i:
                close.loc[d, c] = close.iloc[i - 1][c] * (1 + r)
    return days, close, factors, pd.DataFrame(rows)


def _journal(rows):
    return pd.DataFrame(rows, columns=["trade_date", "code", "action", "shares", "cash_delta", "fee", "quote_date", "raw_price"])


def test_attribution_adds_up_exactly():
    days, close, factors, stocks = _world()
    d = [x.strftime("%Y-%m-%d") for x in days]
    p5 = float(close.iloc[5]["000001"])
    j = _journal([(d[0], "000001", "BUY", 3000, -30010.0, 10.0, d[0], 10.0), (d[0], "600000", "BUY", 2000, -20005.0, 5.0, d[0], 10.0),
                  (d[5], "000001", "SELL", 1000, 1000 * p5 - 20, 20.0, d[5], p5)])
    sh, cash = pa.rebuild(j, 1e5, days)
    assert sh.iloc[4]["000001"] == 3000 and sh.iloc[5]["000001"] == 2000 and cash.iloc[0] == 49985.0
    a = pa.attribute(sh, cash, close, factors, stocks, 1e5)
    out = pa.summarize(a, 1e5, 35.0)
    assert abs(sum(p["pp"] for p in out["parts"]) - out["total_pp"]) < 0.03
    assert abs(out["total_pp"] - (a["nav"].iloc[-1] / 1e5 - 1) * 100) < 0.006
    # 按收盘价成交、收益完全由模型解释:买卖一项只剩手续费
    assert abs(a["trading"].sum() + 35) < 1e-6 and abs(out["trading"]["fees"] + 0.035) < 0.006 and abs(out["trading"]["intraday"]) < 0.011
    json.dumps(out, allow_nan=False)


def test_bonus_and_dividend_and_weekend_rows():
    days = pd.bdate_range("2026-06-01", periods=6)
    j = _journal([("2026-06-01", "000001", "BUY", 100, -1000.0, 0, None, 10.0), ("2026-06-03", "000001", "BONUS", 50, 0.0, 0, None, 0.5),
                  ("2026-06-03", "000001", "DIVIDEND", 100, 30.0, 0, None, 0.3), ("2026-06-06", "000001", "SELL", 150, 1100.0, 0, None, 7.0)])
    sh, cash = pa.rebuild(j, 5000, days)                                        # 06-06 是周六 → 算到 06-08
    assert sh["000001"].tolist() == [100, 100, 150, 150, 150, 0] and cash.tolist() == [4000, 4000, 4030, 4030, 4030, 5130]


def test_mispriced_only_counts_late_quotes():
    o = pd.DataFrame({"000001": [10.0, 12.0]}, index=pd.to_datetime(["2026-10-13", "2026-10-14"]))
    j = _journal([("2026-10-14", "000001", "BUY", 100, 0, 0, "2026-10-13", 10.0), ("2026-10-14", "000001", "SELL", 50, 0, 0, "2026-10-13", 10.0),
                  ("2026-10-14", "000001", "BUY", 100, 0, 0, "2026-10-14", 11.0), ("2026-10-14", "000001", "DIVIDEND", 100, 5, 0, None, 0.05)])
    assert pa.mispriced(j, o) == 100.0


def test_load_model_missing(tmp_path):
    assert rm.load_model(path=str(tmp_path / "none")) is None
