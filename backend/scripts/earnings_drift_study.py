#!/usr/bin/env python3
"""业绩公布后的股价漂移:财报比过去好得多、或公布时涨得多的股票,之后 20 天还会不会继续涨?(只读,不写库)

    cd backend && ../venv-quant/bin/python scripts/earnings_drift_study.py [--staging DIR] [--out x.json]

规则在看结果之前登记(SPEC)。只读到 2025-06-30,最终检验段(2025-07 起)不碰。
和 fin_factors_study 的区别:那边是任何一天都用最新财报排名;这里只看刚公布的股票,并且多了"公布时股价怎么反应"。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Optional

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from scripts.fin_factors_study import bh  # noqa: E402

SPEC = {
    "name": "earnings_drift", "version": 1,
    "question": "财报刚公布的股票里,业绩比自己过去好得多的、或公布时相对大盘涨得多的,之后 20 个交易日是不是还能跑赢?",
    "universe": {"min_listed_days": 244, "drop_amount_frac": 0.2, "only": "最近 20 个交易日内刚公布定期报告的股票;当天少于 200 只就跳过"},
    "periods": {"train": ["2016-06-01", "2023-06-30"], "valid": ["2023-07-01", "2025-06-30"], "final": ["2025-07-01", None]},
    "horizon": 20, "step": 5, "window": 20, "min_stocks": 200, "cost_bps": 30,
    "primary_metric": "resid_ic_t",
    "execution": "公告日当天或之后第一个交易日 = 公布日;业绩类当天收盘后可用,两日涨幅要等第二天收盘;下一个交易日收盘买入,买入那天涨停的不算;持有 20 个交易日",
    "rule": {"q": 0.10, "t_valid": 1.645,
             "test": "每 5 个交易日一个信号日,Rank IC 的 NW t(滞后 3)。信号先去掉申万一级行业和市值,再对市值、21 日反转、12-1 月动量、3 个月换手、行业内市盈率倒数、亏损回归取残差。"
                     "收下 = 训练段残差 IC 为正且 BH 校正后 q < 0.10(5 个一起),验证段残差 IC 的 t > 1.645,且最好一档每次扣 0.3% 之后在两段都跑赢当天刚公布的全部股票;"
                     "只差最后一条 = 只会排序"},
    "seed": 7,
    "variants": {"净利超预期": {"sue": "n_income_attr_p"}, "营收超预期": {"sue": "revenue"}, "公布两日涨幅": {"react": "close-1→close+1"},
                 "公布当天跳空": {"gap": "close-1→open"}, "净利超预期+两日涨幅": {"mean_z": ["净利超预期", "公布两日涨幅"]}},
    "limits": ["超预期 = 单季同比变化 ÷ 过去 8 个季度同比变化的标准差(至少 6 个),不是和分析师预期比;2018 年以前算不出", "业绩预告、快报没算:很多公司正式财报公布时市场早就知道了",
               "信号日集中在 4–5 月、8–9 月、10–11 月,独立的财报季训练段只有约 21 个、验证段约 6 个"],
}
LAGS, SUE_Q, SUE_MIN = 13, 8, 6


def events(v: pd.DataFrame) -> pd.DataFrame:
    """每份定期报告第一次公布:ts_code、known_date、end_date、净利 / 营收超预期(都用公布当天能看到的历史数)。同一天公布两份的只留新的那期。"""
    v = v[v["end_date"].dt.is_quarter_end].copy()
    for c in ("known_date", "end_date"):
        v[c] = v[c].astype("datetime64[ns]")
    first = v.dropna(subset=["n_income_attr_p"]).groupby(["ts_code", "end_date"], as_index=False)["known_date"].min()
    return surprise(v, first[(first["known_date"] - first["end_date"]).dt.days.between(1, 200)])


def surprise(v: pd.DataFrame, first: pd.DataFrame) -> pd.DataFrame:
    """first:哪只股票、哪期、哪天公布 → 加上净利 / 营收超预期和用到的波动(sd_np),只用那天已经公布的版本。"""
    e = first.sort_values("end_date").drop_duplicates(["ts_code", "known_date"], keep="last").sort_values("known_date", kind="stable").reset_index(drop=True)
    right, qn = v.sort_values("known_date", kind="stable"), e["end_date"].dt.quarter.to_numpy()
    X = {c: [] for c in ("n_income_attr_p", "revenue")}
    for k in range(LAGS + 1):
        q = e[["ts_code", "known_date"]].assign(end_date=(e["end_date"].dt.to_period("Q") - k).dt.end_time.dt.normalize().astype("datetime64[ns]"))
        m = pd.merge_asof(q, right, on="known_date", by=["ts_code", "end_date"], direction="backward")
        for c in X:
            X[c].append(m[c].to_numpy(float))
    for c, name in (("n_income_attr_p", "sue_np"), ("revenue", "sue_rev")):
        a = np.array(X[c])
        s = np.array([np.where((qn - 1 - k) % 4 == 0, a[k], a[k] - a[k + 1]) for k in range(LAGS)])   # 单季
        d = s[:-4] - s[4:]                                                     # 往前第 k 季的同比变化
        past = d[1:1 + SUE_Q]
        n = np.isfinite(past).sum(axis=0)
        sd = np.where(n >= SUE_MIN, pd.DataFrame(past).std(ddof=1).to_numpy(), np.nan)
        with np.errstate(all="ignore"):
            e[name] = np.where(sd > 0, d[0] / sd, np.nan)
        e[name.replace("sue", "sd")] = sd
    return e


def reactions(e: pd.DataFrame, open_: pd.DataFrame, close: pd.DataFrame) -> pd.DataFrame:
    """加上公布日(行号 t0)和当时的股价反应,都减去当天全市场中位数。停牌的没有反应。close / open_:日期 × 代码,同一复权。"""
    dates, pos = pd.DatetimeIndex(close.index), {c: i for i, c in enumerate(close.columns)}
    e = e[e["ts_code"].isin(pos)].copy()
    e["t0"] = dates.searchsorted(e["known_date"])
    e = e[(e["t0"] >= 1) & (e["t0"] < len(dates))].reset_index(drop=True)
    return _measure(e, open_, close, pos)


def ordinary_days(e: pd.DataFrame, open_: pd.DataFrame, close: pd.DataFrame, shift: int = 30, clear: int = 5,
                  avoid: Optional[pd.DataFrame] = None) -> pd.DataFrame:
    """对照:同一批股票挪到公布日之后 shift 个交易日,前后 clear 天内没有任何财报公布(avoid 里的也避开),再量同样的跳空和两日涨幅。"""
    real = np.zeros(close.shape, bool)
    pos = {c: i for i, c in enumerate(close.columns)}
    known = e if avoid is None else pd.concat([e, avoid])
    j = known["ts_code"].map(pos).to_numpy(int)
    for k in range(-clear, clear + 1):
        t = known["t0"].to_numpy() + k
        ok = (t >= 0) & (t < len(close))
        real[t[ok], j[ok]] = True
    f = e.assign(t0=e["t0"] + shift)
    f = f[f["t0"] < len(close)]
    f = f[~real[f["t0"].to_numpy(), f["ts_code"].map(pos).to_numpy(int)]].reset_index(drop=True)
    return _measure(f, open_, close, pos)


def _measure(e: pd.DataFrame, open_: pd.DataFrame, close: pd.DataFrame, pos: dict) -> pd.DataFrame:
    C, O = close.to_numpy(float), open_.reindex(index=close.index, columns=close.columns).to_numpy(float)
    t, j = e["t0"].to_numpy(), e["ts_code"].map(pos).to_numpy(int)
    med = lambda x: np.nanmedian(x, axis=1)  # noqa: E731
    with np.errstate(all="ignore"):
        gap = np.vstack([np.full(C.shape[1], np.nan), O[1:] / C[:-1] - 1])
        two = np.full(C.shape, np.nan)
        two[1:-1] = C[2:] / C[:-2] - 1
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        gap, two = gap - med(gap)[:, None], two - med(two)[:, None]
    e["gap"], e["react"] = gap[t, j], two[t, j]
    return e


def fresh_panel(e: pd.DataFrame, col: str, ready: int, close: pd.DataFrame, window: int) -> pd.DataFrame:
    """事件 → 日期 × 代码:公布日 + ready 天收盘后可用,可用起算 window 个交易日内有值;新的公布盖掉旧的(没有值也盖)。"""
    out = np.full(close.shape, np.nan)
    pos = {c: i for i, c in enumerate(close.columns)}
    for t, c, x in e.sort_values("t0", kind="stable")[["t0", "ts_code", col]].itertuples(index=False):
        out[t + ready:t + ready + window, pos[c]] = x
    return pd.DataFrame(out, index=close.index, columns=close.columns)


def limit_up(close: pd.DataFrame, at: Optional[pd.DataFrame] = None) -> pd.DataFrame:
    """收盘(或 at 给的价格,如开盘价)相对昨收到了涨停(按板块,留 0.3 个点误差):这时买不进。"""
    r = close.pct_change(fill_method=None) if at is None else at / close.shift(1) - 1
    lim = pd.DataFrame(0.10, index=close.index, columns=close.columns)
    star = [c for c in close.columns if str(c).startswith("688")]
    gem = [c for c in close.columns if str(c).startswith(("300", "301"))]
    bj = [c for c in close.columns if str(c).startswith(("4", "8", "9"))]
    lim[star], lim[bj] = 0.20, 0.30
    lim.loc[lim.index >= "2020-08-24", gem] = 0.20
    return r >= lim - 0.003


def path(e: pd.DataFrame, col: str, ready: int, close: pd.DataFrame, pool: pd.DataFrame, lo: str, hi: str, days=(1, 5, 10, 20, 40, 60)) -> Optional[dict]:
    """给人看的(不参与判定):每个财报季按信号分五档,买入后第 n 天最好 / 最差一档相对同季全部公布股票的累计超额(%)。"""
    C, pos, idx = close.to_numpy(float), {c: i for i, c in enumerate(close.columns)}, list(close.index)
    d = e.dropna(subset=[col])
    t = d["t0"].to_numpy() + ready
    ok = t + 1 < len(idx)
    d, t = d[ok], t[ok]
    day = np.array(idx)[t]
    keep = (day >= lo) & (day <= hi)
    d, t, day = d[keep], t[keep], day[keep]
    j = d["ts_code"].map(pos).to_numpy(int)
    P = pool.astype(float).reindex(index=close.index, method="ffill").reindex(columns=close.columns).fillna(0).to_numpy() > 0
    keep = P[t, j]
    d, t, j, day = d[keep], t[keep], j[keep], day[keep]
    season = pd.Series(day).str[:7].to_numpy()
    r = pd.Series(d[col].to_numpy()).groupby(season).rank(pct=True).to_numpy()
    out = {"n": int(len(d)), "best": {}, "worst": {}}
    for n in days:
        u = t + 1 + n
        ret = np.where(u < len(idx), C[np.minimum(u, len(idx) - 1), j] / C[t + 1, j] - 1, np.nan)
        x = pd.Series(ret)
        x = x - x.groupby(season).transform("mean")
        out["best"][n], out["worst"][n] = (round(float(x[m].groupby(season[m]).mean().mean() * 100), 2) for m in (r > 0.8, r <= 0.2))
    return out


class Evaluator:
    """信号 → 两段的 IC、残差 IC、五档超额。fwd 已去掉买入日涨停的。"""

    def __init__(self, s, periods: dict, h: int, min_stocks: int, cost_bps: float):
        from services import d2_eval as de

        self.de, self.min_stocks, self.cost = de, min_stocks, cost_bps / 100
        self.base, self.extra = de.baseline_factors(s.close, s.basic, s.industry, s.dates)
        self.fwd = de.forward_returns(s.close, h, 1).where(~limit_up(s.close).shift(-1, fill_value=False)).reindex(index=s.dates)
        days = list(s.close.index)
        at = {d: i for i, d in enumerate(days)}
        self.seg = {g: [d for d in s.dates if lo <= d and at[d] + h + 1 < len(days) and days[at[d] + h + 1] <= hi] for g, (lo, hi) in periods.items() if hi}

    def _resid(self, x: pd.DataFrame):
        x = x.where((x.notna() & self.fwd.notna()).sum(axis=1) >= self.min_stocks)
        return x, self.de.rank_ic_series(self.de.residualize(x, self.base, self.extra), self.fwd)

    def short(self, x: pd.DataFrame) -> dict:
        ric = self._resid(x)[1]
        return {g: {"n": int(ric.reindex(ds).notna().sum()), "resid_ic": round(float(ric.reindex(ds).mean()), 4), "resid_ic_t": round(self.de.nw_t(ric.reindex(ds).dropna(), 3), 2)}
                for g, ds in self.seg.items()}

    def full(self, x: pd.DataFrame) -> dict:
        x, ric = self._resid(x)
        ic, res = self.de.rank_ic_series(x, self.fwd), {}
        for g, ds in self.seg.items():
            i, r = ic.reindex(ds).dropna(), ric.reindex(ds).dropna()
            f = self.fwd.loc[ds].where(x.loc[ds].notna())
            tier = np.ceil(x.loc[ds].where(f.notna()).rank(axis=1, pct=True) * 5)
            ex = f.sub(f.mean(axis=1), axis=0)
            five = [round(float(ex.where(tier == n).mean(axis=1).mean() * 100), 3) for n in range(1, 6)]
            res[g] = {"n": len(i), "coverage": int(x.loc[i.index].notna().sum(axis=1).median()) if len(i) else 0, "ic": round(float(i.mean()), 4), "ic_t": round(self.de.nw_t(i, 3), 2),
                      "resid_ic": round(float(r.mean()), 4), "resid_ic_t": round(self.de.nw_t(r, 3), 2), "quintile_excess_pct": five,
                      "top_net_pct": round(five[4] - self.cost, 3), "by_year": {y: round(float(b.mean()), 3) for y, b in r.groupby(pd.Index(r.index).str[:4])}}
        return res


def judge(results: dict, rule: dict, extra_tests: int = 0) -> None:
    """就地加上 q 和 verdict。extra_tests:同一个问题以前还试过几个,按 p = 1 一起校正(只会更严)。"""
    from scipy.stats import norm

    t = {k: r["train"]["resid_ic_t"] for k, r in results.items()}
    p = pd.Series({**{k: float(norm.sf(x)) if x == x else 1.0 for k, x in t.items()}, **{f"_{i}": 1.0 for i in range(extra_tests)}})
    q = bh(p)
    for k, r in results.items():
        a, b = r["train"], r["valid"]
        r["q"] = round(float(q[k]), 4)
        ranks = q[k] < rule["q"] and a["resid_ic"] > 0 and b["resid_ic_t"] > rule["t_valid"]
        r["verdict"] = "没过" if not ranks else "收下" if min(a["top_net_pct"], b["top_net_pct"]) > 0 else "只会排序"


def main() -> None:
    from services import fin_factors as ff
    from services import study_inputs as si

    ap = argparse.ArgumentParser()
    ap.add_argument("--staging")
    ap.add_argument("--out")
    a = ap.parse_args()
    P, h, w = SPEC["periods"], SPEC["horizon"], SPEC["window"]
    si.FORWARD = h + 1                                                         # 只留 20 天前瞻;数据本身读到 2025-06-30 为止
    s = si.load(P["train"][0], P["valid"][1], step=SPEC["step"], px=("open", "close"), basic=("total_mv", "turnover_rate", "pe_ttm"), staging=a.staging, tail_days=0)
    v = ff.load_versions(staging=a.staging, fields={"income": ["n_income_attr_p", "revenue"]})
    v = v[v["known_date"] <= P["valid"][1]]
    v["ts_code"] = v["ts_code"].str[:6]
    e = reactions(events(v.drop_duplicates(["ts_code", "end_date", "known_date"], keep="last")), s.px["open"], s.close)
    cols = {"净利超预期": ("sue_np", 0), "营收超预期": ("sue_rev", 0), "公布两日涨幅": ("react", 1), "公布当天跳空": ("gap", 0)}
    # 先在当天刚公布的股票里标准化,再去行业和市值
    z = {k: s.clean(fresh_panel(e, c, r, s.close, w).reindex(index=s.dates), neutral=True) for k, (c, r) in cols.items()}
    pair = SPEC["variants"]["净利超预期+两日涨幅"]["mean_z"]
    z["净利超预期+两日涨幅"] = (z[pair[0]] + z[pair[1]]) / 2
    ev = Evaluator(s, P, h, SPEC["min_stocks"], SPEC["cost_bps"])
    seg = ev.seg
    out: dict = {"spec": SPEC, "meta": {**s.meta, "events": len(e)}, "results": {k: ev.full(x) for k, x in z.items()},
                 "paths": {k: {g: path(e, *cols[k], s.close, s.pool.mask, P[g][0], P[g][1]) for g in seg} for k in cols}}
    # 事后加的诊断,不参与判定:平常日子的跳空 / 两日涨幅是不是也一样
    fake = ordinary_days(e, s.px["open"], s.close)
    out["ordinary_days"] = {"note": "看过结果后加的对照,不参与判定", "events": len(fake)}
    for k in ("公布两日涨幅", "公布当天跳空"):
        x = s.clean(fresh_panel(fake, *cols[k], s.close, w).reindex(index=s.dates), neutral=True)
        out["ordinary_days"][k] = ev.short(x)
    print("对照", json.dumps(out["ordinary_days"], ensure_ascii=False))
    judge(out["results"], SPEC["rule"])
    for k, r in out["results"].items():
        print(k, json.dumps(r, ensure_ascii=False))
        print("   路径", json.dumps(out["paths"].get(k), ensure_ascii=False))
    if a.out:
        with open(a.out, "w", encoding="utf-8") as fh:
            json.dump(out, fh, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
