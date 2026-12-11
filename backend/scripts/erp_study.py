#!/usr/bin/env python3
"""D29.9 股权风险溢价(ERP)研究(只读,不写库):ERP = 指数滚动市盈率倒数 − 10 年国债收益率,
检验它对指数未来 20 / 60 / 120 / 250 个交易日收益的预测力。

数据(只读拉取,不落库):
  - 指数 PE_ttm、收盘:Tushare index_dailybasic / index_daily(沪深 300 从 2005-04 起)
  - 中国 10 年国债收益率:akshare bond_zh_us_rate(东财,2002 起)
时点:ERP 用当天收盘后已知的 PE 和收益率,收益从下一个交易日收盘起算(T+1)。

检验:
  - 全样本:未来 h 日对数收益对 ERP 回归,Newey-West t(滞后 h)
  - 分位:ERP 按"截至当天过去 3 年"的滚动分位分五档,每档平均未来收益(只用当时数据)
  - 样本外:扩张窗口回归逐日预测 vs 历史均值,Campbell–Thompson 样本外 R²(> 0 说明比历史均值好)
  - 分段:发现段(--split 前)/ 验证段 各自的系数和 t

用法:
  cd backend && python scripts/erp_study.py [--index 000300.SH,000905.SH] [--split 2015-12-31]
                [--cache x.pkl] [--report x.json]
"""
from __future__ import annotations

import argparse
import json
import os
import pickle
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

HORIZONS = (20, 60, 120, 250)
PCT_WINDOW = 750  # 滚动分位窗口(约 3 年交易日)


def nw_t(y: np.ndarray, x: np.ndarray, lag: int) -> tuple[float, float]:
    """y = a + b x 的 b 和 Newey-West t。"""
    m = np.isfinite(y) & np.isfinite(x)
    y, x = y[m], x[m]
    n = len(y)
    if n < 30:
        return float("nan"), float("nan")
    X = np.column_stack([np.ones(n), x])
    beta, *_ = np.linalg.lstsq(X, y, rcond=None)
    u = y - X @ beta
    xu = X * u[:, None]
    S = xu.T @ xu
    for k in range(1, min(lag, n - 1) + 1):
        w = 1 - k / (lag + 1)
        G = xu[k:].T @ xu[:-k]
        S += w * (G + G.T)
    XtX_inv = np.linalg.inv(X.T @ X)
    V = XtX_inv @ S @ XtX_inv
    se = np.sqrt(V[1, 1]) if V[1, 1] > 0 else float("nan")
    return float(beta[1]), float(beta[1] / se) if se == se and se > 0 else float("nan")


def forward_log_return(close: pd.Series, h: int) -> pd.Series:
    """T 日收盘后的信号 → 从 T+1 收盘到 T+1+h 收盘的对数收益。"""
    lc = np.log(close)
    return lc.shift(-(h + 1)) - lc.shift(-1)


def rolling_pct(s: pd.Series, window: int = PCT_WINDOW, min_periods: int = 250) -> pd.Series:
    """截至当天过去 window 天里当天值的分位(含当天,只用过去数据)。"""
    return s.rolling(window, min_periods=min_periods).apply(lambda a: (a[:-1] < a[-1]).mean() if len(a) > 1 else np.nan,
                                                            raw=True)


def oos_r2(y: pd.Series, x: pd.Series, h: int, min_train: int = 750, min_fit: int = 250) -> dict:
    """扩张窗口:每个 t 只用 y 已实现(t−h−1 之前)的样本回归,预测 y_t;对比历史均值。"""
    d = pd.concat([y.rename("y"), x.rename("x")], axis=1).dropna()
    if len(d) < min_train + 50:
        return {"oos_r2": None, "n": 0}
    yv, xv = d["y"].values, d["x"].values
    err_m, err_h = [], []
    for t in range(min_train, len(d)):
        end = t - h - 1  # 训练集里的 y 必须在 t 之前已经实现
        if end < min_fit:
            continue
        ys, xs = yv[:end], xv[:end]
        b = np.polyfit(xs, ys, 1)
        err_m.append((yv[t] - (b[0] * xv[t] + b[1])) ** 2)
        err_h.append((yv[t] - ys.mean()) ** 2)
    if not err_h:
        return {"oos_r2": None, "n": 0}
    r2 = 1 - np.sum(err_m) / np.sum(err_h)
    return {"oos_r2": round(float(r2), 4), "n": len(err_h), "start": str(pd.Timestamp(d.index[min_train]).date()) if isinstance(d.index, pd.DatetimeIndex) else str(d.index[min_train])}


def study_one(close: pd.Series, erp: pd.Series, split: str, horizons=HORIZONS, pct_window: int = PCT_WINDOW,
              pct_min: int = 250, min_train: int = 750, min_fit: int = 250) -> dict:
    """日频默认参数;月频(美股 Shiller)传 horizons=(1,3,12,36)、pct_window=120 等,单位都是"期"。"""
    d = pd.concat([close.rename("close"), erp.rename("erp")], axis=1).dropna()
    pct = rolling_pct(d["erp"], pct_window, pct_min)
    out: dict = {"start": str(d.index[0].date()), "end": str(d.index[-1].date()), "days": len(d),
                 "erp_now_pct": round(float(d["erp"].iloc[-1]) * 100, 2),
                 "erp_now_rank_3y": round(float(pct.iloc[-1]), 2) if pct.notna().any() else None,
                 "erp_mean_pct": round(float(d["erp"].mean()) * 100, 2), "horizons": {}}
    for h in horizons:
        fwd = forward_log_return(d["close"], h)
        b, t = nw_t(fwd.values, d["erp"].values, h)
        seg = {}
        for name, mask in (("discovery", d.index <= split), ("validation", d.index > split)):
            bs, ts = nw_t(fwd[mask].values, d["erp"][mask].values, h)
            seg[name] = {"beta": round(bs, 3) if bs == bs else None, "nw_t": round(ts, 2) if ts == ts else None,
                         "n": int(mask.sum())}
        tiers = np.ceil(pct * 5).clip(1, 5)
        g = pd.concat([tiers.rename("tier"), fwd.rename("f")], axis=1).dropna().groupby("tier")["f"].mean()
        out["horizons"][str(h)] = {
            "beta": round(b, 3) if b == b else None, "nw_t": round(t, 2) if t == t else None,
            "segments": seg,
            "tier_mean_return_pct": {str(int(k)): round(float(np.expm1(v)) * 100, 2) for k, v in g.items()},
            "oos": oos_r2(fwd, d["erp"], h, min_train, min_fit),
        }
    return out


def load_shiller(path: str, earnings_lag: int = 3) -> pd.DataFrame:
    """Shiller ie_data.xls(Data 页)→ 月度 P、D、E、GS10 和全收益指数 tr、ERP。
    时点:E 是截至当月的 12 个月盈利,公布有滞后,往后挪 earnings_lag 个月才算已知;P 是当月日收盘均值。"""
    d = pd.read_excel(path, sheet_name="Data", header=7)
    d = d[pd.to_numeric(d["Date"], errors="coerce").notna()].copy()
    ym = d["Date"].astype(float).map(lambda x: f"{int(x)}-{int(round((x - int(x)) * 100)):02d}")
    d.index = pd.to_datetime(ym) + pd.offsets.MonthEnd(0)
    out = pd.DataFrame({k: pd.to_numeric(d[c], errors="coerce") for k, c in
                        (("P", "P"), ("D", "D"), ("E", "E"), ("gs10", "Rate GS10"))}).dropna(subset=["P"])
    div = out["D"].ffill() / 12
    out["tr"] = (out["P"] + div).div(out["P"].shift(1)).fillna(1).cumprod()
    out["erp"] = out["E"].shift(earnings_lag) / out["P"] - out["gs10"] / 100
    return out


def load_data(indices: list[str], cache: str | None) -> dict:
    if cache and os.path.exists(cache):
        with open(cache, "rb") as fh:
            return pickle.load(fh)
    import akshare as ak

    from services.tushare_adapter import _pro

    pro = _pro()
    data: dict = {"index": {}}
    for code in indices:
        parts = []
        for a, b in (("20050101", "20141231"), ("20150101", "20261231")):
            parts.append(pro.index_dailybasic(ts_code=code, start_date=a, end_date=b, fields="trade_date,pe_ttm"))
        pe = pd.concat(parts).drop_duplicates("trade_date")
        px = []
        for a, b in (("20050101", "20121231"), ("20130101", "20201231"), ("20210101", "20261231")):
            px.append(pro.index_daily(ts_code=code, start_date=a, end_date=b, fields="trade_date,close"))
        px = pd.concat(px).drop_duplicates("trade_date")
        df = pe.merge(px, on="trade_date", how="inner")
        df.index = pd.to_datetime(df.pop("trade_date"))
        data["index"][code] = df.sort_index()
    y = ak.bond_zh_us_rate(start_date="20020101")
    y.index = pd.to_datetime(y["日期"])
    data["cn10y"] = y["中国国债收益率10年"].astype(float).sort_index()
    if cache:
        with open(cache, "wb") as fh:
            pickle.dump(data, fh)
    return data


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--index", default="000300.SH,000905.SH,000001.SH")
    ap.add_argument("--split", default="2015-12-31")
    ap.add_argument("--cache", default=None, help="拉取结果缓存(pickle,只放会话临时目录)")
    ap.add_argument("--us-shiller", default=None, help="Shiller ie_data.xls 路径:加做标普 500 月度 ERP")
    ap.add_argument("--us-split", default="1990-12-31")
    ap.add_argument("--report", default=None)
    args = ap.parse_args(argv)
    t0 = time.time()
    data = load_data(args.index.split(","), args.cache)
    y10 = data["cn10y"].ffill(limit=5) / 100
    out: dict = {"params": {"split": args.split, "horizons": HORIZONS, "pct_window": PCT_WINDOW,
                            "erp": "1/PE_ttm − 中国 10 年国债收益率"}, "results": {}}
    for code, df in data["index"].items():
        pe = df["pe_ttm"].where(df["pe_ttm"] > 0)
        erp = (1 / pe) - y10.reindex(df.index).ffill(limit=5)
        r = study_one(df["close"], erp, args.split)
        out["results"][code] = r
        print(f"\n[{code}] {r['start']}~{r['end']} 当前 ERP {r['erp_now_pct']}%(3 年分位 {r['erp_now_rank_3y']},"
              f"均值 {r['erp_mean_pct']}%)")
        for h, x in r["horizons"].items():
            s = x["segments"]
            print(f"  {h:>3} 日:β {x['beta']} t {x['nw_t']} | 发现 t {s['discovery']['nw_t']} 验证 t "
                  f"{s['validation']['nw_t']} | 样本外 R² {x['oos']['oos_r2']} | 五档收益% {x['tier_mean_return_pct']}")
    if args.us_shiller:
        us = load_shiller(args.us_shiller)
        res = {}
        for name, lo in (("1881 起", "1881-01-01"), ("1960 起", "1960-01-01")):
            u = us[us.index >= lo]
            r = study_one(u["tr"], u["erp"], args.us_split, horizons=(1, 3, 12, 36), pct_window=120, pct_min=60,
                          min_train=240, min_fit=120)
            res[name] = r
            print(f"\n[标普 500 · Shiller 月度 · {name}] {r['start']}~{r['end']} 最新 ERP {r['erp_now_pct']}%"
                  f"(10 年分位 {r['erp_now_rank_3y']},均值 {r['erp_mean_pct']}%)")
            for h, x in r["horizons"].items():
                sg = x["segments"]
                print(f"  {h:>2} 月:β {x['beta']} t {x['nw_t']} | 发现 t {sg['discovery']['nw_t']} 验证 t "
                      f"{sg['validation']['nw_t']} | 样本外 R² {x['oos']['oos_r2']} | 五档收益% {x['tier_mean_return_pct']}")
        out["results"]["SP500_shiller"] = {"note": "E 往后挪 3 个月算已知;收益用含股息的全收益;月度 P 是当月均价,信号后隔一个月起算",
                                           "data_end": str(us.index[-1].date()),
                                           "earnings_end": str(us["E"].dropna().index[-1].date()), **res}
    out["seconds"] = round(time.time() - t0)
    if args.report:
        with open(args.report, "w", encoding="utf-8") as fh:
            json.dump(out, fh, ensure_ascii=False, indent=2, default=str)
    print("\n只读:未写库")
    return 0


if __name__ == "__main__":
    sys.exit(main())
