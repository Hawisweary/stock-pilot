#!/usr/bin/env python3
"""业绩预告 / 快报公布后的漂移:市场第一次知道业绩的那天,效果是不是比正式财报更大、够不够付手续费?(只读,不写库)

    cd backend && ../venv-quant/bin/python scripts/earnings_alerts_study.py --staging DIR [--out x.json]

接着 earnings_drift_study(正式财报)做,算法、股票池、判定都用那边的函数。规则在看结果之前登记(SPEC)。只读到 2025-06-30,最终检验段不碰。
预告、快报先用 stage3_download.py --sets alerts 下载到 <staging>/alerts。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from scripts import earnings_drift_study as ed  # noqa: E402

SPEC = {
    "name": "earnings_alerts", "version": 1,
    "question": "业绩预告、快报往往比正式财报早。在市场第一次知道业绩的那天,业绩好的、股价反应好的,之后 20 个交易日是不是还能跑赢,并且够付手续费?",
    "universe": {**ed.SPEC["universe"], "only": "最近 20 个交易日内刚有这类公布的股票;当天少于 200 只就跳过"},
    "periods": ed.SPEC["periods"], "horizon": 20, "step": 5, "window": 20, "min_stocks": 200, "cost_bps": 30,
    "primary_metric": "resid_ic_t", "execution": ed.SPEC["execution"],
    "events": {"预告": "每只股票每期第一份预告;和正式财报同一天发的不算(2019 年前约四成,分不清是谁的反应)", "首次消息": "每只股票每期的预告、快报、正式财报里最早的一份",
               "财报意外": "正式财报公布时,和之前最近一份预告(取上下限中间)或快报比"},
    "rule": {**ed.SPEC["rule"], "test": ed.SPEC["rule"]["test"].replace("5 个一起", "6 个加上 earnings_drift 的 5 个一起,后者按 p = 1 算")},
    "seed": 7,
    "variants": {"预告净利超预期": {"set": "预告", "col": "sue_np"}, "预告当天跳空": {"set": "预告", "col": "gap"}, "预告两日涨幅": {"set": "预告", "col": "react"},
                 "首次消息净利超预期": {"set": "首次消息", "col": "sue_np"}, "首次消息当天跳空": {"set": "首次消息", "col": "gap"},
                 "财报比预告好": {"set": "财报意外", "col": "vs_alert"}},
    "diagnostics": ["不参与判定:平常日子的跳空对照(挪 30 个交易日,避开所有公布日)", "不参与判定:各类公布日的平均跳空幅度是平时的几倍"],
    "limits": ["超预期是和自己过去比:预告累计净利 − 上季累计 = 单季,再和去年同季比,除以过去 8 个季度同比变化的标准差", "预告不是人人都发:亏损、扭亏、大增大减的才必须发,天生偏向变化大的公司;深市 2022 年起不再要求一季报、三季报预告,之后样本少很多",
               "快报只有年报季多,验证段只有两季,不单独测"],
}


def load_alerts(staging: str) -> pd.DataFrame:
    """→ ts_code(6 位)、end_date、known_date、kind、np(累计归母净利,元;预告取上下限中间,没有就空)。"""
    read = lambda n: pd.concat([x for x in (pd.read_parquet(p) for p in sorted(Path(staging, "alerts", n).glob("*.parquet"))) if len(x)], ignore_index=True)  # noqa: E731
    f, x = read("forecast"), read("express")
    f["np"], f["kind"] = f[["net_profit_min", "net_profit_max"]].mean(axis=1) * 1e4, "预告"      # 万元 → 元
    x["np"], x["kind"] = x["n_income"], "快报"
    d = pd.concat([t[["ts_code", "end_date", "ann_date", "kind", "np"]] for t in (f, x)], ignore_index=True)
    d["ts_code"], d["end_date"], d["known_date"] = d["ts_code"].str[:6], pd.to_datetime(d["end_date"]), pd.to_datetime(d["ann_date"])
    d = d[(d["known_date"] - d["end_date"]).dt.days.between(-100, 200)]
    return d.drop(columns="ann_date").sort_values(["known_date", "kind"], kind="stable").reset_index(drop=True)


def with_alerts(v: pd.DataFrame, alerts: pd.DataFrame) -> pd.DataFrame:
    """把预告、快报当成"更早的一版净利"插进财报版本表;正式财报当天及以后公布的预告不要(会盖掉真数)。"""
    first = v.dropna(subset=["n_income_attr_p"]).groupby(["ts_code", "end_date"])["known_date"].min().rename("report")
    a = alerts.dropna(subset=["np"]).join(first, on=["ts_code", "end_date"])
    a = a[a["report"].isna() | (a["known_date"] < a["report"])]
    a = a.drop_duplicates(["ts_code", "end_date", "known_date"], keep="last").rename(columns={"np": "n_income_attr_p"})
    return pd.concat([v, a[["ts_code", "end_date", "known_date", "n_income_attr_p"]]], ignore_index=True)


def event_sets(v: pd.DataFrame, alerts: pd.DataFrame) -> dict:
    """→ {预告 / 首次消息 / 财报意外: 事件表(含 sue_np;财报意外含 vs_alert)}。"""
    key = ["ts_code", "end_date"]
    rep = v.dropna(subset=["n_income_attr_p"]).groupby(key, as_index=False)["known_date"].min()
    rep = rep[(rep["known_date"] - rep["end_date"]).dt.days.between(1, 200)]
    vv = with_alerts(v, alerts)
    fc = alerts[alerts["kind"] == "预告"].drop_duplicates(key)[[*key, "known_date"]]
    any_first = pd.concat([alerts[[*key, "known_date"]], rep]).sort_values("known_date", kind="stable").drop_duplicates(key)
    same = set(zip(rep["ts_code"], rep["known_date"]))
    fc = fc[[k not in same for k in zip(fc["ts_code"], fc["known_date"])]]
    out = {"预告": ed.surprise(vv, fc), "首次消息": ed.surprise(vv, any_first)}
    e = ed.surprise(v, rep)
    est = alerts.dropna(subset=["np"])[[*key, "known_date", "np"]].sort_values("known_date", kind="stable")
    e = pd.merge_asof(e.sort_values("known_date", kind="stable"), est, on="known_date", by=key, direction="backward", allow_exact_matches=False)
    real = v.dropna(subset=["n_income_attr_p"]).sort_values("known_date").drop_duplicates(key)[[*key, "n_income_attr_p"]]
    e = e.merge(real, on=key, how="left")
    e["vs_alert"] = (e["n_income_attr_p"] - e["np"]) / e["sd_np"]
    out["财报意外"] = e
    return out


def main() -> None:
    from services import fin_factors as ff
    from services import study_inputs as si

    ap = argparse.ArgumentParser()
    ap.add_argument("--staging", required=True)
    ap.add_argument("--out")
    a = ap.parse_args()
    P, h, w, hi = SPEC["periods"], SPEC["horizon"], SPEC["window"], SPEC["periods"]["valid"][1]
    si.FORWARD = h + 1
    s = si.load(P["train"][0], hi, step=SPEC["step"], px=("open", "close"), basic=("total_mv", "turnover_rate", "pe_ttm"), staging=a.staging, tail_days=0)
    v = ff.load_versions(staging=a.staging, fields={"income": ["n_income_attr_p", "revenue"]})
    v = v[(v["known_date"] <= hi) & v["end_date"].dt.is_quarter_end].copy()
    v["ts_code"] = v["ts_code"].str[:6]
    v = v.drop_duplicates(["ts_code", "end_date", "known_date"], keep="last")
    for c in ("known_date", "end_date"):
        v[c] = v[c].astype("datetime64[ns]")
    al = load_alerts(a.staging)
    al = al[al["known_date"] <= hi]
    sets = {k: ed.reactions(e, s.px["open"], s.close) for k, e in event_sets(v, al).items()}
    ready = {"react": 1}
    panel = lambda e, c: s.clean(ed.fresh_panel(e, c, ready.get(c, 0), s.close, w).reindex(index=s.dates), neutral=True)  # noqa: E731
    ev = ed.Evaluator(s, P, h, SPEC["min_stocks"], SPEC["cost_bps"])
    out: dict = {"spec": SPEC, "meta": {**s.meta, "events": {k: len(e) for k, e in sets.items()}}, "results": {}, "paths": {}}
    for k, c in SPEC["variants"].items():
        e = sets[c["set"]]
        if c["col"] == "vs_alert":
            e = e[e["vs_alert"].notna()]
        out["results"][k] = ev.full(panel(e, c["col"]))
        out["paths"][k] = {g: ed.path(e, c["col"], ready.get(c["col"], 0), s.close, s.pool.mask, *P[g]) for g in ev.seg}
    ed.judge(out["results"], SPEC["rule"], extra_tests=5)
    every = pd.concat([sets["首次消息"], sets["预告"], sets["财报意外"]])[["ts_code", "t0"]]
    out["ordinary_days"] = {k: ev.short(panel(ed.ordinary_days(sets[k], s.px["open"], s.close, avoid=every), "gap")) for k in ("预告", "首次消息")}
    usual = float(ed.ordinary_days(sets["首次消息"], s.px["open"], s.close, avoid=every)["gap"].abs().mean())
    rep = sets["财报意外"]
    out["gap_vs_usual"] = {n: round(float(e["gap"].abs().mean()) / usual, 2) for n, e in
                           (("预告", sets["预告"]), ("正式财报:之前有预告 / 快报", rep[rep["np"].notna()]), ("正式财报:之前没有", rep[rep["np"].isna()]))}
    for k, r in out["results"].items():
        print(k, json.dumps(r, ensure_ascii=False))
        print("   路径", json.dumps(out["paths"][k], ensure_ascii=False))
    print("对照", json.dumps(out["ordinary_days"], ensure_ascii=False), "跳空幅度是平时的几倍", json.dumps(out["gap_vs_usual"], ensure_ascii=False), out["meta"]["events"])
    if a.out:
        with open(a.out, "w", encoding="utf-8") as fh:
            json.dump(out, fh, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
