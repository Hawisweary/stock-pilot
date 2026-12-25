#!/usr/bin/env python3
"""预告最差的不买:选股前先去掉业绩预告最差的一批,已有策略和整个股票池会不会多赚?(只读,不写库)

    python scripts/forecast_exclude_study.py --cache DIR --staging DIR [--out x.json]

规则在看结果之前登记(SPEC)。线索来自 earnings_alerts_study(同一段数据),通过也只算参考。只读到 2025-06-30。
--cache 和 strategy_checkup.py 共用(行情、信号算一次两三分钟,之后直接读)。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import earnings_alerts_study as ea  # noqa: E402
from scripts import earnings_drift_study as ed  # noqa: E402
from scripts import strategy_checkup as ck  # noqa: E402
from services import strategy_checkup as sc  # noqa: E402

BOOKS = {k: v for k, v in ck.SPEC["variants"].items() if k != "turtle"}
SPEC = {
    "name": "forecast_exclude", "version": 1,
    "question": "选股前先去掉业绩预告最差的一批股票,扣掉费用后,已有策略和整个股票池平均买会不会比不去掉时多赚?",
    "universe": {"min_listed_days": 244, "drop_amount_frac": 0.2},
    "periods": {"train": ["2017-07-01", "2023-06-30"], "valid": ["2023-07-01", "2025-06-30"], "final": ["2025-07-01", None]},
    "horizon": 20, "primary_metric": "diff_t",
    "flag": {"worst": 0.2, "keep_days": 60, "window_days": 244, "min_events": 200,
             "how": "一份新预告出来,和过去 244 个交易日(含当天)的全部预告比,排在最差的 20% 就标记,从公布日收盘后起 60 个交易日不买;期间出了新预告就按新的重判。和正式财报同一天发的预告不算"},
    "targets": {"策略平均": "7 个只靠行情的策略(strategy_checkup 的默认只数、调仓频率、费用、错开开始日),每天的差取平均", "股票池": "整个股票池平均买,每 20 个交易日重新平均,扣同样费用,4 个开始日"},
    "rule": {"q": 0.10, "t_valid": 1.645,
             "test": "每天 去掉后的净收益 − 不去掉的净收益,Newey-West t(滞后 20)。2 种标记 × 2 个对象一起做 BH。一个对象通过 = 训练段平均差大于 0 且 q < 0.10,验证段平均差大于 0 且 t > 1.645。"
                     "策略平均通过 = 收下;只有股票池通过 = 只在大范围分散时有用;都不过 = 没过"},
    "seed": 7,
    "variants": {"净利最差两成": {"col": "sue_np"}, "跳空最差两成": {"col": "gap"}},
    "diagnostics": ["不参与判定:每个策略各自的差", "不参与判定:同一个月发预告的公司里随机挑同样多只来排除,1000 遍,看股票池的好处是不是随便排除发预告的公司也有"],
    "limits": ["线索就来自这两段数据,通过也不是独立证据", "没测 V5 评分类策略(评分历史只从 2026-06 开始)和海龟(按天进出)", "策略只买 5–10 只,被排除的本来就少,差别小不等于没用"],
}


def flags(e: pd.DataFrame, col: str, shape: tuple, pos: dict, f: dict = SPEC["flag"]) -> tuple[np.ndarray, pd.DataFrame]:
    """→ (日期 × 代码:收盘后处在"不买"期, 每份预告是不是最差的一批)。只和当天及以前的预告比。"""
    d = e.dropna(subset=[col]).sort_values("t0", kind="stable").reset_index(drop=True)
    t, x = d["t0"].to_numpy(int), d[col].to_numpy(float)
    bad = np.zeros(len(d), bool)
    for day in np.unique(t):
        a, b = np.searchsorted(t, day - f["window_days"], "right"), np.searchsorted(t, day, "right")
        if b - a >= f["min_events"]:
            now = np.arange(np.searchsorted(t, day), b)
            bad[now] = x[now] <= np.quantile(x[a:b], f["worst"])
    return spread(t, d["ts_code"].map(pos).to_numpy(int), bad, shape, f["keep_days"]), d.assign(bad=bad)


def spread(t: np.ndarray, j: np.ndarray, bad: np.ndarray, shape: tuple, keep: int) -> np.ndarray:
    out = np.zeros(shape, bool)
    for a, c, b in zip(t, j, bad):                                             # t 从早到晚:新预告盖掉旧的
        out[a:a + keep, c] = b
    return out


def random_pool_gain(m: sc.Market, d: pd.DataFrame, shape: tuple, pos: dict, first: int, seg: dict, draws: int = 1000, seed: int = 7) -> dict:
    """股票池不扣费用的好处(每年 %),和随机排除同月同样多份预告的比。只看每 20 天一次的调仓日。"""
    keep, rng = SPEC["flag"]["keep_days"], np.random.default_rng(seed)
    t, j = d["t0"].to_numpy(int), d["ts_code"].map(pos).to_numpy(int)
    month = pd.factorize(pd.Series(np.array(m.days)[t]).str[:7])[0]
    days = np.array([x for x in range(first, shape[0] - 20, 5)])
    ok = m.pool[days - 1] & m.can_buy[days]
    r = np.where(ok, m.open[days + 20] / m.open[days] - 1, 0.0)
    last = np.full((len(days), shape[1]), -1)                                  # 每个调仓日、每只股票,最近一份预告的行号
    for i in range(len(t)):
        a, b = np.searchsorted(days - 1, [t[i], t[i] + keep])
        last[a:b, j[i]] = i
    row, col = np.nonzero((last >= 0) & ok)
    ev, rr, n, tot = last[row, col], r[row, col], ok.sum(axis=1), r.sum(axis=1)

    def gain(bad):
        w = bad[ev].astype(float)
        k, s = np.bincount(row, w, len(days)), np.bincount(row, w * rr, len(days))
        return (tot - s) / (n - k) - tot / n

    order = np.argsort(month, kind="stable")
    mine, bad = gain(d["bad"].to_numpy()), d["bad"].to_numpy()
    sims = np.empty((draws, len(days)))
    for i in range(draws):
        mix = order[np.lexsort((rng.random(len(order)), month[order]))]        # 同一个月内打乱
        b = np.empty(len(bad), bool)
        b[mix] = bad[order]
        sims[i] = gain(b)
    out = {}
    for g, q in seg.items():
        w = q[days] & q[np.minimum(days + 20, shape[0] - 1)]
        x, y, k = mine[w].mean(), sims[:, w].mean(axis=1), 244 / 20 * 100
        out[g] = {"gross_ann_pct": round(float(x * k), 2), "p_random": round(sc.beat_random(x, y), 4), "random_band_pct": [round(float(z * k), 2) for z in np.quantile(y, [0.05, 0.5, 0.95])]}
    return out


def compare(a: np.ndarray, b: np.ndarray) -> dict:
    from services.d2_eval import nw_t

    d = (a - b)[np.isfinite(a) & np.isfinite(b)]
    return {"diff_ann_pct": round(float(d.mean() * 24400), 2), "t": round(nw_t(d, 20), 2)}


def judge(res: dict, rule: dict) -> None:
    """res[标记][对象][段] → 就地加 q、pass、verdict。"""
    from scipy.stats import norm

    from services.factor_admission import bh

    ts = {(v, o): res[v][o]["train"]["t"] for v in res for o in SPEC["targets"]}
    q = bh(pd.Series({f"{v}|{o}": float(norm.sf(t)) for (v, o), t in ts.items()}))
    for v, r in res.items():
        for o in SPEC["targets"]:
            a, b = r[o]["train"], r[o]["valid"]
            r[o]["q"] = round(float(q[f"{v}|{o}"]), 4)
            r[o]["pass"] = bool(q[f"{v}|{o}"] < rule["q"] and a["diff_ann_pct"] > 0 and b["diff_ann_pct"] > 0 and b["t"] > rule["t_valid"])
        r["verdict"] = "收下" if r["策略平均"]["pass"] else "只在大范围分散时有用" if r["股票池"]["pass"] else "没过"


def main(argv=None) -> int:
    from services import arctic_store as st
    from services import fin_factors as ff
    from services.study_inputs import wide

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--cache", type=Path, required=True)
    ap.add_argument("--staging", required=True)
    ap.add_argument("--out", type=Path)
    a = ap.parse_args(argv)
    t0, P, hi = time.time(), SPEC["periods"], SPEC["periods"]["valid"][1]
    m, sig, _, first, meta = ck.load_all(a.staging, a.cache)
    days, shape, pos = np.array(m.days), m.close.shape, {c: i for i, c in enumerate(m.codes)}
    seg = {g: (days >= P[g][0]) & (days <= P[g][1]) for g in ("train", "valid")}
    long = st.read_daily(m.days[0], m.days[-1], columns=["open", "close"], adjust="qfq", lib=st.get_library(st.LIB_CN, create=False))
    o, c = (wide(long[k]).reindex(index=m.days, columns=m.codes) for k in ("open", "close"))
    v = ff.load_versions(staging=a.staging, fields={"income": ["n_income_attr_p", "revenue"]})
    v = v[(v["known_date"] <= hi) & v["end_date"].dt.is_quarter_end].copy()
    v["ts_code"] = v["ts_code"].str[:6]
    v = v.drop_duplicates(["ts_code", "end_date", "known_date"], keep="last").astype({"known_date": "datetime64[ns]", "end_date": "datetime64[ns]"})
    al = ea.load_alerts(a.staging)
    e = ed.reactions(ea.event_sets(v, al[al["known_date"] <= hi])["预告"], o, c)
    print(f"数据 {time.time() - t0:.0f} 秒,预告 {len(e)} 份", flush=True)

    everyone = np.where(np.isfinite(m.close), 0.0, np.nan)
    sig = {k: sig[k] for k in BOOKS} | {"股票池": everyone}
    plan = {k: (x["n"], x["step"], range(5) if x["step"] == 5 else range(0, 20, 5)) for k, x in BOOKS.items()} | {"股票池": (None, 20, range(0, 20, 5))}
    jitter = {off: np.random.default_rng(SPEC["seed"] + off).random(shape) * 1e-9 for off in range(0, 20) if off < 5 or off % 5 == 0}   # 同分的先后固定,去掉前后才可比

    def book(k, block=None):
        n, step, offs = plan[k]
        bs = [sc.run_book(m, np.where(block, np.nan, sig[k] + jitter[x]) if block is not None else sig[k] + jitter[x], n, step, x, first, np.random.default_rng(0)) for x in offs]
        return np.nanmean([b["ret"] for b in bs], axis=0), bs

    base = {k: book(k) for k in plan}
    out: dict = {"spec": SPEC, "meta": {**meta, "forecasts": len(e)}, "base": {k: {g: sc.summary(np.where(q, r, np.nan), np.where(q, base["股票池"][0], np.nan)) for g, q in seg.items()} for k, (r, _) in base.items()}, "results": {}}
    for name, cfg in SPEC["variants"].items():
        block, d = flags(e, cfg["col"], shape, pos)
        alt = {k: book(k, block) for k in plan}
        cut = lambda x, q: np.where(q, x, np.nan)  # noqa: E731
        each = {k: {g: compare(cut(alt[k][0], q), cut(base[k][0], q)) for g, q in seg.items()} for k in plan}
        for k in BOOKS:
            tr = [(t - 1, cs) for b in base[k][1] for t, cs in b["picks"] if days[t] >= P["train"][0]]
            each[k]["picks_blocked_pct"] = round(100 * sum(block[t, cs].sum() for t, cs in tr) / max(1, sum(len(cs) for _, cs in tr)), 1)
        avg = {g: compare(np.mean([cut(alt[k][0], q) for k in BOOKS], axis=0), np.mean([cut(base[k][0], q) for k in BOOKS], axis=0)) for g, q in seg.items()}
        share = {g: round(100 * float((block & m.pool)[q].sum() / m.pool[q].sum()), 1) for g, q in seg.items()}
        out["results"][name] = {"策略平均": avg, "股票池": each.pop("股票池"), "each": each, "pool_blocked_pct": share, "flagged": int(d["bad"].sum()), "random": random_pool_gain(m, d, shape, pos, first, seg)}
    judge(out["results"], SPEC["rule"])
    for k, r in out["results"].items():
        print(k, json.dumps(r, ensure_ascii=False))
    print("原样", json.dumps({k: {g: [x["ann_pct"], x["max_dd_pct"]] for g, x in r.items()} for k, r in out["base"].items()}, ensure_ascii=False))
    if a.out:
        a.out.write_text(json.dumps(out, ensure_ascii=False, indent=1, default=float) + "\n", encoding="utf-8")
    print(f"{time.time() - t0:.0f} 秒")
    return 0


if __name__ == "__main__":
    sys.exit(main())
