"""「动量」类选股信号 D15 体检(只读):纯动量(模拟盘 #10 现用)、量能平稳、低波动,外加 20 / 60 日动量作参照。

    python scripts/momentum_d15.py                       # 2016-01 起,每 5 个交易日一个信号日(对应每周调仓)
    python scripts/momentum_d15.py --start 2023-06-01 --report /tmp/x.json

口径和线上公式一致(services/strategy_selector.py),只取排序:
- mom10:10 日累计收益(logistic 映射不改排序);mom10_live 再去掉动量崩溃(20 日 < 0 且 10 日 < 20 日)的股票,即线上能被选中的
- volume_stability:10 / (|当天量 / 25 日均量 − 1| + 0.1),当天无成交不打分
- low_vol:24 日日收益标准差取负(越稳越高)
- 只看 20 日均成交额 > 2000 万的股票;ArcticDB 前复权行情,含退市股
报告和 V5 维度体检同一套(scripts/v5_dim_d15.py 的 d15_report:多期限 IC + NW t、逐年、分档、基线相关 / 残差 IC、随机因子对照、
涨跌市、换手),另加每期前 10 只扣双边 30bp 成本后的超额(对应模拟盘每周调仓前 10 只)。不写库。
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import timedelta
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import config  # noqa: E402
from scripts.v5_dim_d15 import _wide, d15_report  # noqa: E402
from services import d2_eval as de  # noqa: E402

SIGNALS = ("mom10", "mom10_live", "volume_stability", "low_vol", "mom20", "mom60")


def build_signals(close: pd.DataFrame, vol: pd.DataFrame, amt: pd.DataFrame) -> dict[str, pd.DataFrame]:
    rets = close.pct_change(fill_method=None)
    mom10 = rets.rolling(10, min_periods=10).sum()
    mom20 = rets.rolling(20, min_periods=20).sum()
    traded = vol > 0
    liquid = amt.rolling(20, min_periods=20).mean() > 2e7
    crash = (mom20 < 0) & (mom10 < mom20)
    vavg = vol.rolling(25, min_periods=25).mean()
    out = {
        "mom10": mom10,
        "mom10_live": mom10.where(~crash),
        "volume_stability": 10 / ((vol / vavg.where(vavg > 0) - 1).abs() + 0.1),
        "low_vol": -rets.rolling(24, min_periods=24).std(ddof=0),
        "mom20": mom20,
        "mom60": rets.rolling(60, min_periods=60).sum(),
    }
    return {k: v.where(liquid & traded) for k, v in out.items()}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--start", default="2016-01-01")
    ap.add_argument("--end", default=None)
    ap.add_argument("--step", type=int, default=5)
    ap.add_argument("--top-n", type=int, default=10)
    ap.add_argument("--cost-bps", type=float, default=30.0)
    ap.add_argument("--signals", default=",".join(SIGNALS))
    ap.add_argument("--report", default=None)
    a = ap.parse_args(argv)
    names = [s for s in a.signals.split(",") if s in SIGNALS]

    from services import arctic_store as st
    from services.industry_normalize import normalize_industry

    lib = st.get_library(st.LIB_CN, create=False)
    lo = pd.Timestamp(a.start) - timedelta(days=420)
    hi = pd.Timestamp(a.end) + timedelta(days=110) if a.end else None
    px = st.read_daily(lo, hi, columns=["close", "volume", "amount"], adjust="qfq", lib=lib)
    close, vol, amt = (_wide(px[c]) for c in ("close", "volume", "amount"))
    del px
    b = st.read_panel(st.BASIC, lo, hi, columns=["total_mv", "turnover_rate", "pe_ttm", "pb"], lib=lib)
    basic = {c: _wide(b[c]).reindex(index=close.index, columns=close.columns) for c in b.columns}
    del b
    conn = sqlite3.connect(f"file:{config.DB_PATH}?mode=ro", uri=True, timeout=30)
    srows = conn.execute("SELECT code, industry_sw, industry_sw2 FROM stocks").fetchall()
    conn.close()
    industry = pd.Series({c: (normalize_industry(i2) or i2) if i2 else (normalize_industry(i1) or i1 or "其他")
                          for c, i1, i2 in srows if c})

    tdates = list(close.index)
    last_ok = tdates[-61] if len(tdates) > 61 else tdates[-1]
    end = min(a.end or last_ok, last_ok)
    dates = [d for d in tdates if a.start <= d <= end][::a.step]
    print(f"信号日 {len(dates)} 个:{dates[0]} ~ {dates[-1]},每 {a.step} 个交易日;信号 {names}", flush=True)

    sigs = {k: v.reindex(index=dates) for k, v in build_signals(close, vol, amt).items() if k in names}
    base, extra = de.baseline_factors(close, basic, industry, dates)
    lag = int(getattr(config, "IC_ENTRY_LAG", 1) or 0)
    fwd_step = de.forward_returns(close, a.step, lag).reindex(index=dates)
    out: dict = {"params": {"start": dates[0], "end": dates[-1], "step": a.step, "signal_dates": len(dates),
                            "entry_lag": lag, "top_n": a.top_n, "cost_bps": a.cost_bps,
                            "industry_mode": "current", "liquidity": "20日均成交额>2000万"}, "results": {}}
    for k in names:
        r = d15_report(sigs[k], close, base, extra, a.step, lag, tiers=5)
        t = de.topn_excess(sigs[k], fwd_step, 1, top_n=a.top_n, round_trip_bps=a.cost_bps)
        if len(t):
            per_year = 252 / a.step
            ex = t["excess"]
            r["topn"] = {"periods": int(len(t)), "excess_mean_pct": round(float(ex.mean()) * 100, 3),
                         "excess_ann_pct": round(float((1 + ex).prod() ** (per_year / len(ex)) - 1) * 100, 1),
                         "excess_nw_t": round(de.nw_t(ex.values, 0), 2),
                         "turnover": round(float(t["turnover"].mean()), 2),
                         "excess_by_year_pct": {y: round(float(((1 + g).prod() - 1) * 100), 1)
                                                for y, g in ex.groupby(t["date"].astype(str).str[:4].values)}}
        out["results"][k] = r
        tn = r.get("topn", {})
        print(f"[{k}] 覆盖 {r['coverage_median']} | 5日 IC {r['ic_5d']['mean']} t {r['ic_5d']['nw_t']} | "
              f"20日 IC {r['ic_20d']['mean']} t {r['ic_20d']['nw_t']} | 随机 {r.get('ic_over_random_sd')}σ | "
              f"残差 {r['resid_ic_20d']['mean']} t {r['resid_ic_20d']['nw_t']} | 最大基线相关 {r['max_abs_corr']} | "
              f"单调 {r.get('monotonicity')} | 前{a.top_n}扣费超额 年化 {tn.get('excess_ann_pct')}% t {tn.get('excess_nw_t')} | "
              f"逐年 IC {r.get('ic_by_year')}", flush=True)
    if a.report:
        with open(a.report, "w", encoding="utf-8") as fh:
            json.dump(out, fh, ensure_ascii=False, indent=2, default=str)
    print("只读:未写库")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
