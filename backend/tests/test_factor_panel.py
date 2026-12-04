"""技术因子向量化(factor_panel)与现有逐股写法(ohlcv_technical_factors / _calc_rsi)逐项一致。不联网、不读库。

F023 ADX、F031 改成了标准 Wilder 算法(现有 _adx 把时间倒过来算),不比对,单独测性质。
"""
from __future__ import annotations

import math
import os
import sys

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from services import factor_panel as fp  # noqa: E402
from services.factor_factory import _calc_rsi  # noqa: E402
from services.ohlcv_technical_factors import compute_ohlcv_factors  # noqa: E402

COMPARE = [f for f in fp.FACTOR_IDS if f not in ("F023", "F031")]


def _make(seed=7) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    days = pd.bdate_range("2025-01-01", periods=320).strftime("%Y-%m-%d")
    rows = []
    for i, n in enumerate([320, 300, 15, 40, 280, 121]):           # 第 3 只不足 21 根
        start = rng.integers(0, len(days) - n + 1)
        c = 10 * np.exp(np.cumsum(rng.normal(0, 0.02, n)))
        if i == 1:
            c[100:110] = c[99]                                       # 连续涨停 / 停在一个价
        o = c * (1 + rng.normal(0, 0.005, n))
        h = np.maximum(c, o) * (1 + rng.uniform(0, 0.02, n))
        lo = np.minimum(c, o) * (1 - rng.uniform(0, 0.02, n))
        v = rng.integers(1e5, 1e7, n).astype(float)
        t = rng.uniform(0.1, 5, n)
        o[rng.random(n) < 0.03] = 0.0                                # 开盘价缺(按收盘价)
        h[rng.random(n) < 0.02] = np.nan
        v[rng.random(n) < 0.02] = 0.0
        t[rng.random(n) < 0.1] = np.nan                              # 换手缺
        if i == 1:
            v[100:110] = 5e5                                         # 量也不变
        for k in range(n):
            rows.append((f"{i:06d}", days[start + k], c[k], o[k], h[k], lo[k], v[k], t[k]))
    return pd.DataFrame(rows, columns=["code", "trade_date", "close", "open", "high", "low", "volume", "turnover"])


def _reference(df: pd.DataFrame) -> pd.DataFrame:
    """逐只股票、逐天模拟 load_quote_panel(最新在前、最多 260 根)+ _compute_technical_factors。"""
    out = []
    nn = lambda x: None if (x is None or (isinstance(x, float) and math.isnan(x))) else x  # noqa: E731
    for code, g in df.sort_values(["code", "trade_date"]).groupby("code"):
        recs = g.to_dict("records")
        for k in range(len(recs)):
            win = recs[max(0, k + 1 - fp.LOOKBACK): k + 1][::-1]
            panel = {
                "closes": [r["close"] for r in win],
                "opens": [nn(r["open"]) or r["close"] for r in win],
                "highs": [nn(r["high"]) or r["close"] for r in win],
                "lows": [nn(r["low"]) or r["close"] for r in win],
                "vols": [nn(r["volume"]) or 0 for r in win],
                "turnovers": [nn(r["turnover"]) for r in win],
                "margins": [],
                "n_bars": len(win),
            }
            row = {"code": code, "trade_date": recs[k]["trade_date"]}
            if panel["n_bars"] >= fp.MIN_BARS:
                row.update(compute_ohlcv_factors(panel))
                cl = panel["closes"]
                row["F012"] = _calc_rsi(cl)
                row["F013"] = 1.0 if sum(cl[:5]) / 5 > sum(cl[:20]) / 20 else -1.0
            out.append(row)
    return pd.DataFrame(out)


def test_panel_matches_per_stock():
    df = _make()
    got = fp.compute_panel(df).set_index(["code", "trade_date"])
    ref = _reference(df).set_index(["code", "trade_date"]).reindex(got.index)
    total = mism = 0
    for f in COMPARE:
        a = got[f].to_numpy(dtype=float)
        b = ref[f].to_numpy(dtype=float) if f in ref else np.full(len(got), np.nan)
        both_nan = np.isnan(a) & np.isnan(b)
        close = np.isclose(a, b, atol=1.01e-4, rtol=0)            # 求和顺序不同,4 位小数偶尔差最后一位
        bad = ~(both_nan | close)
        total += len(a)
        mism += int(bad.sum())
        assert not bad.any(), f"{f}: {int(bad.sum())} 处不一致,例 {list(zip(got.index[bad][:3], a[bad][:3], b[bad][:3]))}"
        exact = np.mean((a == b) | both_nan)
        assert exact > 0.995, f"{f} 完全相同的比例只有 {exact:.3%}"
    assert total > 0 and mism == 0


def test_short_history_gives_nothing():
    df = _make()
    got = fp.compute_panel(df)
    assert got[got["code"] == "000002"][fp.FACTOR_IDS].isna().all().all()   # 只有 15 根


def test_adx_v2_sane():
    """标准 ADX:单边上涨时高、来回震荡时低;F031 在 ADX < 20 时为 0。"""
    n = 120
    up = pd.DataFrame({"code": "U", "trade_date": pd.bdate_range("2025-01-01", periods=n).strftime("%Y-%m-%d"),
                       "close": np.linspace(10, 30, n)})
    up["open"], up["high"], up["low"], up["volume"] = up["close"], up["close"] * 1.01, up["close"] * 0.99, 1e6
    zz = up.copy()
    zz["code"] = "Z"
    zz["close"] = 10 + np.where(np.arange(n) % 2 == 0, 0.5, -0.5)
    zz["open"], zz["high"], zz["low"] = zz["close"], zz["close"] * 1.01, zz["close"] * 0.99
    got = fp.compute_panel(pd.concat([up, zz])).set_index("code")
    assert got.loc["U", "F023"].iloc[-1] > 50 and got.loc["U", "F031"].iloc[-1] == 1.0
    assert got.loc["Z", "F023"].iloc[-1] < 20 and got.loc["Z", "F031"].iloc[-1] == 0.0
    assert got.loc["U", "F023"].iloc[:28].isna().all()


def test_px_scale_makes_f028_point_in_time():
    """前复权价 + px_scale 算出的 F028 = 用当天原始价算的(除权日之外),且不随复权基准变化。"""
    df = _make()
    df = df[df["code"] == "000000"].copy()
    raw = fp.compute_panel(df).set_index("trade_date")["F028"]
    q = df.copy()
    for col in ("close", "open", "high", "low"):
        q[col] = q[col] * 0.37                                      # 换一个复权基准
    q["px_scale"] = 1 / 0.37
    got = fp.compute_panel(q).set_index("trade_date")["F028"]
    assert np.allclose(got.dropna(), raw.dropna(), atol=1.01e-4, rtol=0)
