"""主力资金实验:取数清理、滚动占比、开盘成交、判定(方向由训练段定)。"""
import numpy as np
import pandas as pd

from scripts import moneyflow_study as mf

D = [f"2024-01-{i:02d}" for i in range(1, 9)]


def test_tidy_drops_unbalanced_rows():
    d = pd.DataFrame({"code": list("abc"), "trade_date": D[:3], "main": 1.0, "elg": 1.0, "net": 1.0, "buy": [100.0, 100, 0], "sell": [101.0, 120, 0]})
    x = mf.tidy(d)
    assert list(x["code"]) == ["a"] and x["amt"].iloc[0] == 100.5


def test_ratio_uses_sums_and_needs_most_days():
    x = pd.DataFrame({"a": [1.0, 2, 3, np.nan, 5], "b": [1.0, np.nan, np.nan, 1, 1]}, D[:5])
    amt = pd.DataFrame(10.0, D[:5], ["a", "b"]).where(x.notna())
    r = mf.ratio(x, amt, 5)
    assert r.loc[D[4], "a"] == 11 / 40 and np.isnan(r.loc[D[4], "b"]) and np.isnan(r.loc[D[2], "a"])


def test_open_returns_and_open_limit_up():
    c = pd.DataFrame({"600001": [10.0, 10, 11, 12], "600002": [10.0, 11, 11, 11]}, D[:4])
    o = pd.DataFrame({"600001": [10.0, 10, 10.5, 12], "600002": [10.0, 11, 12, 12]}, D[:4])          # 600002 第 2 天开盘就涨停
    r = mf.open_returns(o, c, 1)
    assert abs(r.loc[D[0], "600001"] - 0.05) < 1e-12 and np.isnan(r.loc[D[0], "600002"]) and abs(r.loc[D[1], "600002"]) < 1e-12
    assert r.iloc[-2:].isna().all().all()


def _r(t, tv, five, five_v=None):
    return {g: {"resid_ic": x / 100, "resid_ic_t": x, "quintile_excess_pct": f} for g, x, f in (("train", t, five), ("valid", tv, five_v or five))}


def test_judge_takes_direction_from_training():
    up, down = [-1.0, 0, 0, 0, 1.0], [1.0, 0, 0, 0, -1.0]
    res = {"正": _r(5, 3, up), "反": _r(-5, -3, down), "反向不一致": _r(-5, 3, down), "贵": _r(5, 3, [0, 0, 0, 0, 0.2]), "弱": _r(0.5, 3, up), "空": _r(float("nan"), 3, up)}
    mf.judge(res, mf.SPEC["rule"], 0.3)
    assert [res[k]["verdict"] for k in ("正", "反", "反向不一致", "贵", "弱", "空")] == ["收下", "收下", "没用", "只会排序", "没用", "没用"]
    assert res["反"]["direction"] == "流入多的差" and res["反"]["train"]["best_net_pct"] == 0.7
