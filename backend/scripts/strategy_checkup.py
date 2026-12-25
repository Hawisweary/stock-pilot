#!/usr/bin/env python3
"""D3 策略体检:只靠行情的 8 个策略,2016 年以来扣掉费用后比整个股票池平均买多赚吗?比瞎选强吗?只读,不写库。

    python scripts/strategy_checkup.py --cache DIR [--staging DIR] --out x.json
    python scripts/strategy_checkup.py --snapshot x.json                     # 整理成页面用的 services/strategy_checkup.json,不重算

选股规则照 services/strategy_selector.py 的回测写法,用默认只数和调仓频率。规则在看结果之前登记(SPEC),只读到 2025-06-30。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from services import strategy_checkup as sc  # noqa: E402

SPEC = {
    "name": "strategy_checkup", "version": 1,
    "question": "只靠行情的 8 个策略,扣掉费用后有没有比整个股票池平均买多赚,又是不是比瞎选强?",
    "universe": {"min_listed_days": 244, "drop_amount_frac": 0.2},
    "periods": {"train": ["2016-01-01", "2023-06-30"], "valid": ["2023-07-01", "2025-06-30"], "final": ["2025-07-01", None]},
    "horizon": 5,
    "primary_metric": "net_excess_t",
    "execution": "收盘后选股,次日开盘成交,停牌和开盘涨跌停的不成交;买 0.131%、卖 0.181%;每周的按 5 个开始日、每月的按 4 个开始日各跑一份取平均",
    "rule": {"q": 0.10, "p_valid": 0.10,
             "test": "两段都要:扣费后每年比股票池平均多赚(大于 0)。并且不算费用时比同样只数瞎选 1000 遍强:训练段 8 个策略一起做 BH 校正 q < 0.10,"
                     "验证段瞎选里不比它差的不到 10%。海龟和随机买入、同样止损的 200 遍比"},
    "seed": 7,
    "variants": {"momentum": {"n": 5, "step": 5}, "volume_stability": {"n": 5, "step": 5}, "low_volatility": {"n": 10, "step": 5},
                 "dual_ma": {"n": 10, "step": 5}, "reversal": {"n": 10, "step": 5}, "dividend_defensive": {"n": 10, "step": 20},
                 "sector_rotation": {"n": 10, "step": 20}, "turtle": {"n": 5, "step": 1}},
    "limits": ["反转没加质量分 ≥ 40 的条件,双均线没按 V5 综合分排先后(历史上没有这些分),同分的随机买",
               "红利防御只测了股息率前 10(当时回测的写法,页面上叫高股息);模拟盘的写法要用质量分和估值分,历史上没有,回测 12/24 已改成和模拟盘一样", "动量没加熊市门槛;前 5 名几乎总是过得去",
               "股票池去掉了 ST、上市不满一年和成交最少的两成,比线上的选股范围窄", "验证段只有两年", "V5 各维度的策略 2026-06 才有评分历史,没评"],
}
LABEL = {"momentum": "动量", "volume_stability": "量能平稳", "low_volatility": "低波动", "dual_ma": "双均线", "reversal": "反转",
         "dividend_defensive": "高股息", "sector_rotation": "行业轮动", "turtle": "海龟"}
DRAWS, TURTLE_DRAWS = 1000, 200


RULE = {"momentum": "买近 10 天涨得最多的 5 只，每周换", "volume_stability": "买成交量最接近平时的 5 只，每周换", "low_volatility": "买近 20 天最平稳的 10 只，每周换",
        "dual_ma": "买 5 日线在 20 日线上面、趋势也够强的 10 只，每周换", "reversal": "买近 20 天跌得最多的 10 只，每周换",
        "dividend_defensive": "买股息率最高的 10 只，每月换", "sector_rotation": "在近 5 天领先的行业里买涨得最多的 10 只，每月换",
        "turtle": "买创 20 天新高的，最多 5 只，跌破止损才卖"}


def snapshot(d: dict) -> dict:
    """结果 → 页面要的几个数。净值换成"当初 100 块,现在剩多少"。"""
    keep = ("ann_pct", "pool_ann_pct", "net_excess_ann_pct", "net_excess_t", "max_dd_pct", "gross_excess_ann_pct", "p_random", "random_band_pct")
    P, nav = d["spec"]["periods"], d["nav"]
    out = [{"id": k, "name": LABEL[k], "rule": RULE[k], "pass": r["pass"], "beats_random": r["beats_random"], "turnover": r["turnover"],
            "train": {x: r["train"][x] for x in keep}, "valid": {x: r["valid"][x] for x in keep}, "nav": [round(v * 100, 2) for v in nav[k]]}
           for k, r in d["results"].items()]
    return {"periods": {g: P[g] for g in ("train", "valid")}, "months": nav["month"], "pool": [round(v * 100, 2) for v in nav["pool"]],
            "strategies": sorted(out, key=lambda x: -x["nav"][-1]), "limits": SPEC["limits"]}


def _ma_chunk(job) -> pd.DataFrame:
    codes, start, end, uri = job
    if uri:
        os.environ["AFR_ARCTIC_URI"] = uri
    from scripts.arctic_factor_backfill import load_inputs
    from services import arctic_store as st
    from services import factor_panel as fp

    p = fp.compute_panel(load_inputs(st.get_library(st.LIB_CN, create=False), start, end, codes=codes))[["trade_date", "code", "F031"]]
    p["code"] = p["code"].str[:6]
    return p.astype({"F031": "float32"}).pivot(index="trade_date", columns="code", values="F031")


def dual_ma(close: pd.DataFrame, ts_codes: list, cache: Path) -> pd.DataFrame:
    f = cache / f"f031_{close.index[0]}_{close.index[-1]}.parquet"
    if not f.exists():
        jobs = [(ts_codes[i:i + 300], close.index[0], close.index[-1], os.getenv("AFR_ARCTIC_URI")) for i in range(0, len(ts_codes), 300)]
        with ProcessPoolExecutor(3) as ex:
            x = pd.concat(ex.map(_ma_chunk, jobs), axis=1)
        x.index = x.index.strftime("%Y-%m-%d")
        x.to_parquet(f)
    return pd.read_parquet(f).reindex(index=close.index, columns=close.columns)


def signals(px: dict, dv: pd.DataFrame, industry: pd.DataFrame, pool: pd.DataFrame, f031: pd.DataFrame) -> dict[str, np.ndarray]:
    """每个策略每天每只股票的分,越高越先买;空 = 不能买。写法对应 strategy_selector.compute_backtest_day_scores。"""
    c = px["close"].ffill()
    r = c.pct_change(fill_method=None)
    live = px["volume"].fillna(0) > 0
    m10, m20 = r.rolling(10).sum(), r.rolling(20).sum()
    v = px["volume"]
    dev = (v / v.rolling(21, min_periods=12).mean() - 1).abs()
    sd = r.rolling(20, min_periods=12).std(ddof=0)
    rise20 = c / c.shift(20) - 1
    hi, lo = px["high"].shift(1).rolling(20, min_periods=12).max(), px["low"].shift(1).rolling(20, min_periods=12).min()
    pos = ((c - lo) / (hi - lo).where(hi > lo)).clip(0, 1) * 100
    r5 = (c / c.shift(5) - 1).where(pool)
    long = pd.DataFrame({"r": r5.stack(), "ind": industry.where(pool).stack()}).dropna()
    by = long.groupby([long.index.get_level_values(0), "ind"])["r"].transform("mean")
    hot = by - long.groupby(level=0)["r"].transform("mean") >= 0.01
    sector = long["r"].where(hot & (long["r"] >= 0)).unstack().reindex(index=c.index, columns=c.columns)
    out = {
        "momentum": m10.where(~((m20 < 0) & (m10 < m20)) & (m10 >= 0)),
        "volume_stability": -dev.where(live),
        "low_volatility": -sd.where((sd > 0) & live),
        "dual_ma": pd.DataFrame(1.0, c.index, c.columns).where(f031 >= 0.5),
        "reversal": -rise20.where(rise20 <= 0),
        "dividend_defensive": dv.where(dv > 0),
        "sector_rotation": sector,
        "turtle": pos.where(pos >= 60),
    }
    return {k: x.where(live).to_numpy(float) for k, x in out.items()}


def limits(days: list, codes: list) -> pd.DataFrame:
    from services.trading_costs import limit_pct

    d0, d1 = "2020-08-21", "2020-08-24"                                   # 创业板 8-24 起 20%
    old, new = (np.array([limit_pct(c, d) or 999 for c in codes], float) for d in (d0, d1))
    return pd.DataFrame(np.where((np.array(days) < d1)[:, None], old, new), days, codes)


def load_all(staging, cache: Path):
    """读行情、算信号要两三分钟,存一份在 cache(改了 signals 就删掉它)。"""
    import pickle

    f = cache / "inputs.pkl"
    if not f.exists():
        f.write_bytes(pickle.dumps(_load_all(staging, cache), protocol=5))
    return pickle.loads(f.read_bytes())


def _load_all(staging, cache: Path):
    from services import arctic_store as st
    from services import research_clean as rc
    from services.study_inputs import day_str, relabel, wide

    lib, (start, end) = st.get_library(st.LIB_CN, create=False), (SPEC["periods"]["train"][0], SPEC["periods"]["valid"][1])
    ctx = rc.load_context(start, end, lib=lib, staging=staging)
    ts, pool, industry, meta = list(ctx.pool.mask.columns), relabel(ctx.pool.mask), relabel(ctx.industry), dict(ctx.source)
    del ctx
    lo = pd.Timestamp(start) - pd.Timedelta(days=90)
    long = st.read_daily(lo, end, columns=["open", "high", "low", "close", "volume"], adjust="qfq", lib=lib)
    px = {k: wide(long[k]) for k in long}
    idx, cols = px["close"].index, [c for c in px["close"].columns if c in pool.columns]
    del long
    px = {k: v.reindex(columns=cols) for k, v in px.items()}
    dv = wide(st.read_panel(st.BASIC, lo, end, columns=["dv_ttm"], lib=lib)["dv_ttm"]).reindex(index=idx, columns=cols).ffill(limit=3)
    first = list(idx).index(day_str(pool.index)[0]) + 1
    pool = pool.reindex(index=idx, columns=cols)
    pool = pool.where(pool.notna(), False).astype(bool)
    sig = signals(px, dv, industry.reindex(index=idx, columns=cols), pool, dual_ma(px["close"], ts, cache))
    m = sc.market(px["open"], px["close"], pool, limits(list(idx), cols))
    return m, sig, sc.atr(px["high"], px["low"], px["close"].ffill()), first, meta


def main(argv=None) -> int:
    from services.factor_admission import bh

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--cache", type=Path)
    ap.add_argument("--staging")
    ap.add_argument("--out", type=Path)
    ap.add_argument("--snapshot", type=Path, help="只把这份结果整理成页面用的快照")
    a = ap.parse_args(argv)
    if a.snapshot:
        sc.PATH.write_text(json.dumps(snapshot(json.loads(a.snapshot.read_text())), ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"已写 {sc.PATH.name}")
        return 0
    if not a.cache:
        ap.error("要给 --cache")
    t0, P = time.time(), SPEC["periods"]
    m, sig, atr, first, meta = load_all(a.staging, a.cache)
    days = np.array(m.days)
    seg = {g: (days >= P[g][0]) & (days <= P[g][1]) for g in ("train", "valid")}
    print(f"{len(m.days)} 天 × {len(m.codes)} 只,数据 {time.time() - t0:.0f} 秒", flush=True)
    bench = sc.pool_return(m, first)
    res, navs = {}, {}
    for k, v in SPEC["variants"].items():
        n, step = v["n"], v["step"]
        if k == "turtle":
            books = [sc.run_turtle(m, sig[k], atr, n, first, np.random.default_rng(SPEC["seed"] + i)) for i in range(5)]
            anyone = np.where(np.isfinite(sig["volume_stability"]), 0.0, np.nan)                        # 当天有成交的都能买
            rnd = np.array([sc.run_turtle(m, anyone, atr, n, first, np.random.default_rng(1000 + i))["ret"] for i in range(TURTLE_DRAWS)])
        else:
            offs = range(5) if step == 5 else range(0, 20, 5)
            books = [sc.run_book(m, sig[k], n, step, o, first, np.random.default_rng(SPEC["seed"] + o)) for o in offs]
            trades = [t for b in books for t, _ in b["picks"]]
            mine = np.concatenate([sc.period_excess(m, b["picks"], step) for b in books])
            rnd = sc.random_excess(m, trades, n, step, DRAWS, np.random.default_rng(SPEC["seed"]))
        ret = np.nanmean([b["ret"] for b in books], axis=0)
        r = {"turnover": round(float(np.mean([b["turnover"] for b in books])), 1)}
        for g, q in seg.items():
            r[g] = sc.summary(np.where(q, ret, np.nan), np.where(q, bench, np.nan))
            if k == "turtle":
                x, y = float(np.nanmean((ret - bench)[q])), np.nanmean((rnd - bench)[:, q], axis=1)
                scale = 244
            else:
                w = np.array([q[t] and t + step < len(days) and q[t + step] for t in trades])
                x, y, scale = float(np.nanmean(mine[w])), np.nanmean(rnd[w], axis=0), 244 / step
            r[g] |= {"gross_excess_ann_pct": round(x * scale * 100, 1), "p_random": round(sc.beat_random(x, y), 4),
                     "random_band_pct": [round(float(z) * scale * 100, 1) for z in np.quantile(y, [0.05, 0.5, 0.95])]}
        res[k] = r
        navs[k] = pd.Series(ret, days)
    q = bh(pd.Series({k: r["train"]["p_random"] for k, r in res.items()}))
    for k, r in res.items():
        a1, b1 = r["train"], r["valid"]
        a1["q"] = round(float(q[k]), 4)
        r["beats_random"] = bool(a1["q"] < SPEC["rule"]["q"] and b1["p_random"] < SPEC["rule"]["p_valid"])
        r["pass"] = bool(r["beats_random"] and a1["net_excess_ann_pct"] > 0 and b1["net_excess_ann_pct"] > 0)
        print(k, json.dumps(r, ensure_ascii=False))
    nav = pd.DataFrame({**navs, "pool": pd.Series(bench, days)}).iloc[first + 20:].fillna(0).add(1).cumprod()
    month = nav.groupby(nav.index.str[:7]).last().round(3)
    if a.out:
        a.out.write_text(json.dumps({"spec": SPEC, "meta": meta, "results": res, "nav": {"month": list(month.index), **{k: list(month[k]) for k in month}}},
                                    ensure_ascii=False, indent=1, default=float) + "\n")
    print(f"{time.time() - t0:.0f} 秒")
    return 0


if __name__ == "__main__":
    sys.exit(main())
