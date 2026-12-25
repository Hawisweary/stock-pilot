#!/usr/bin/env python3
"""D24 "主力资金净流入"有没有用:大单 / 超大单净流入多的股票,之后 1、5、20 个交易日是不是更好?(只读,不写库)

    cd backend && ../venv-quant/bin/python scripts/moneyflow_study.py --cache DIR [--staging DIR] [--out x.json]

规则在看结果之前登记(SPEC)。只读到 2025-06-30,最终检验段(2025-07 起)不碰。
第一次从库里读资金流(约 800 万行,4 个进程,约 1 分钟),存进 --cache,之后直接读。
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
from scripts.earnings_drift_study import Evaluator, limit_up  # noqa: E402
from scripts.fin_factors_study import bh  # noqa: E402

SPEC = {
    "name": "moneyflow", "version": 1,
    "question": "大单、超大单净流入(行情软件里的'主力资金')占成交额高的股票,之后 1 / 5 / 20 个交易日是不是能跑赢?去掉同期涨跌和 5 个基线因子以后还剩多少?",
    "universe": {"min_listed_days": 244, "drop_amount_frac": 0.2, "only": "当天有资金流数据的;少于 500 只就跳过"},
    "periods": {"train": ["2016-06-01", "2023-06-30"], "valid": ["2023-07-01", "2025-06-30"], "final": ["2025-07-01", None]},
    "horizon": 20, "horizons": [1, 5, 20], "step": 5, "min_stocks": 500, "cost_bps": 30,
    "primary_metric": "resid_ic_t",
    "execution": "收盘后知道资金流,次日开盘买(开盘就涨停的不算),持有 1 / 5 / 20 个交易日后开盘卖",
    "rule": {"q": 0.10, "t_valid": 1.645,
             "test": "每 5 个交易日一个信号日,Rank IC 的 NW t(滞后 3)。信号先去掉申万一级行业和市值,再对市值、21 日反转、12-1 月动量、3 个月换手、行业内市盈率倒数、亏损,以及当天和近 5 日涨跌取残差。"
                     "方向不预设,由训练段残差 IC 的正负定;双侧 p,5 个信号 × 3 个期限 = 15 个一起 BH。有用 = 训练段 q < 0.10,验证段方向相同且 |t| > 1.645;"
                     "收下 = 有用,而且按这个方向最好的一档每次扣 0.3% 之后在两段都跑赢当天全部有数据的股票;有用但扣费后不赚 = 只会排序"},
    "seed": 7,
    "variants": {"主力1日": {"col": "main", "w": 1}, "主力5日": {"col": "main", "w": 5}, "主力20日": {"col": "main", "w": 20},
                 "超大单5日": {"col": "elg", "w": 5}, "主动净流入5日": {"col": "net", "w": 5}},
    "definitions": {"main": "(大单 + 超大单 买入 − 卖出)÷ 成交额", "elg": "超大单 (买入 − 卖出)÷ 成交额", "net": "Tushare 的净流入额 ÷ 成交额(按主动买卖算,和前两个不是一回事)"},
    "diagnostics": ["不参与判定:去掉同期涨跌之前的 IC", "不参与判定:市值大 / 中 / 小三组、大盘近 60 日涨 / 跌各自的残差 IC", "不参与判定:资金流和同期涨跌的相关", "不参与判定:有数据的股票本身比股票池多赚多少(退市股没有资金流,看幸存者偏差)"],
    "limits": ["库里只有现在还在跟踪的股票的资金流,退市的没有", "按成交单大小分类,拆单的大户会被算成小单", "每个期限都按每次来回 0.3% 扣,没省去连续持有的部分"],
}


def _read(ids: tuple) -> pd.DataFrame:
    from db_util import connect_db

    conn = connect_db(ro=True)
    try:
        return pd.read_sql(
            "SELECT s.code, m.trade_date, m.buy_lg_amount + m.buy_elg_amount - m.sell_lg_amount - m.sell_elg_amount AS main, m.buy_elg_amount - m.sell_elg_amount AS elg, m.net_mf_amount AS net, "
            "m.buy_sm_amount + m.buy_md_amount + m.buy_lg_amount + m.buy_elg_amount AS buy, m.sell_sm_amount + m.sell_md_amount + m.sell_lg_amount + m.sell_elg_amount AS sell "
            "FROM stocks s JOIN stock_moneyflow_l2_daily m ON m.stock_id = s.id WHERE length(s.code) = 6 AND s.id % 4 = ? AND m.trade_date BETWEEN ? AND ?", conn, params=ids)
    finally:
        conn.close()


def tidy(d: pd.DataFrame) -> pd.DataFrame:
    """买卖总额应该相等,差 5% 以上的不要;除以成交额要用的是平均值。"""
    amt = (d["buy"] + d["sell"]) / 2
    return d.assign(amt=amt)[(amt > 0) & ((d["buy"] - d["sell"]).abs() <= 0.05 * amt)][["code", "trade_date", "main", "elg", "net", "amt"]]


def flows(cache: Path, lo: str, hi: str) -> dict:
    """→ {main / elg / net / amt: 日期 × 代码,元}。"""
    f = cache / f"moneyflow_{lo}_{hi}.parquet"
    if not f.exists():
        from multiprocessing import get_context

        with get_context("spawn").Pool(4) as p:
            d = tidy(pd.concat(p.map(_read, [(i, lo, hi) for i in range(4)])))
        d.astype({c: "float32" for c in ("main", "elg", "net", "amt")}).to_parquet(f, index=False)
    d = pd.read_parquet(f)
    return {c: d.pivot(index="trade_date", columns="code", values=c) for c in ("main", "elg", "net", "amt")}


def ratio(x: pd.DataFrame, amt: pd.DataFrame, w: int) -> pd.DataFrame:
    """w 天合计净流入 ÷ 同几天的成交额;至少八成的日子有数据。"""
    n = max(1, int(np.ceil(w * 0.8)))
    return x.rolling(w, min_periods=n).sum() / amt.rolling(w, min_periods=n).sum()


def open_returns(open_: pd.DataFrame, close: pd.DataFrame, h: int) -> pd.DataFrame:
    """次日开盘买、h 个交易日后开盘卖;次日开盘就涨停的没有。"""
    return (open_.shift(-1 - h) / open_.shift(-1) - 1).where(~limit_up(close, open_).shift(-1, fill_value=False))


def judge(res: dict, rule: dict, cost: float) -> None:
    """res["信号|期限"][段] → 加 direction、q、两段最好一档扣费后、verdict。"""
    from scipy.stats import norm

    q = bh(pd.Series({k: float(2 * norm.sf(abs(r["train"]["resid_ic_t"]))) if r["train"]["resid_ic_t"] == r["train"]["resid_ic_t"] else 1.0 for k, r in res.items()}))
    for k, r in res.items():
        a, b = r["train"], r["valid"]
        up = a["resid_ic"] > 0
        r["q"], r["direction"] = round(float(q[k]), 4), "流入多的好" if up else "流入多的差"
        for x in (a, b):
            x["best_net_pct"] = round(x["quintile_excess_pct"][4 if up else 0] - cost, 3)
        ok = q[k] < rule["q"] and (b["resid_ic_t"] if up else -b["resid_ic_t"]) > rule["t_valid"]
        r["verdict"] = "没用" if not ok else "收下" if min(a["best_net_pct"], b["best_net_pct"]) > 0 else "只会排序"


def main(argv=None) -> int:
    from services import study_inputs as si

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--cache", type=Path, required=True)
    ap.add_argument("--staging")
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    P, V = SPEC["periods"], SPEC["variants"]
    si.FORWARD = 22
    fl = flows(a.cache, "2016-01-01", P["valid"][1])
    s = si.load(P["train"][0], P["valid"][1], step=SPEC["step"], px=("open", "close"), basic=("total_mv", "turnover_rate", "pe_ttm"), staging=a.staging, tail_days=0)
    if (n := int(fl["amt"].loc[P["train"][0]:].notna().sum(axis=1).median())) < 1500:
        raise SystemExit(f"资金流每天只有 {n} 只,取数不对")
    fl = {c: x.reindex(index=s.close.index, columns=s.close.columns) for c, x in fl.items()}
    raw = {k: ratio(fl[c["col"]], fl["amt"], c["w"]).reindex(index=s.dates) for k, c in V.items()}
    z = {k: s.clean(x, neutral=True) for k, x in raw.items()}
    ev = Evaluator(s, P, 21, SPEC["min_stocks"], SPEC["cost_bps"])                # 21:最长的期限次日开盘买、第 21 天开盘卖,每段末尾留够
    base = ev.base
    past = {n: (s.close / s.close.shift(n) - 1).reindex(index=s.dates) for n in (1, 5, 20)}
    pool = s.pool.mask.astype(bool)
    mv = s.basic["total_mv"].reindex(index=s.dates).where(pool).rank(axis=1, pct=True)
    level = (1 + s.close.pct_change(fill_method=None).mean(axis=1)).cumprod()
    rising = (level / level.shift(60) - 1).reindex(s.dates) > 0
    groups = {"小市值": mv <= 1 / 3, "中市值": (mv > 1 / 3) & (mv <= 2 / 3), "大市值": mv > 2 / 3}
    out: dict = {"spec": SPEC, "meta": s.meta, "results": {}, "same_period_corr": {}, "coverage": {}}
    for k, c in V.items():
        x = raw[k].where(pool)
        out["same_period_corr"][k] = round(float(x.rank(axis=1).corrwith(past[c["w"]].where(x.notna()).rank(axis=1), axis=1).mean()), 3)
    has = raw["主力1日"].notna() & pool
    for h in SPEC["horizons"]:
        ev.fwd = open_returns(s.px["open"], s.close, h).reindex(index=s.dates)
        f = ev.fwd.where(pool)
        out["coverage"][h] = {g: {"有数据的占": round(float(has.loc[ds].sum().sum() / pool.loc[ds].sum().sum()), 3),
                                  "有数据的比股票池多赚%": round(float((f.loc[ds].where(has.loc[ds]).mean(axis=1) - f.loc[ds].mean(axis=1)).mean() * 100), 3)} for g, ds in ev.seg.items()}
        for k, x in z.items():
            ev.base = base
            before = ev.short(x)
            ev.base = {**base, "ret1": past[1], "ret5": past[5]}
            r = ev.full(x)
            for g in ev.seg:
                r[g]["before_return_control"] = {"resid_ic": before[g]["resid_ic"], "t": before[g]["resid_ic_t"]}
            xx, ric = ev._resid(x)
            r["by_market"] = {g: {n: [round(float(ric.reindex(ds)[m].mean()), 4), round(ev.de.nw_t(ric.reindex(ds)[m].dropna(), 3), 1)]
                                  for n, m in (("大盘涨", rising.reindex(ds).to_numpy()), ("大盘跌", ~rising.reindex(ds).to_numpy()))} for g, ds in ev.seg.items()}
            keep, ev.min_stocks = ev.min_stocks, 150
            r["by_size"] = {n: {g: [v["resid_ic"], v["resid_ic_t"]] for g, v in ev.short(x.where(m)).items()} for n, m in groups.items()} if h == 5 else None
            ev.min_stocks = keep
            out["results"][f"{k}|{h}"] = r
        print("期限", h, flush=True)
    judge(out["results"], SPEC["rule"], SPEC["cost_bps"] / 100)
    print("和同期涨跌的相关", out["same_period_corr"])
    print("覆盖", json.dumps(out["coverage"], ensure_ascii=False))
    for k, r in out["results"].items():
        print(k, json.dumps(r, ensure_ascii=False))
    if a.out:
        Path(a.out).write_text(json.dumps(out, ensure_ascii=False, indent=1, default=float) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
