#!/usr/bin/env python3
"""D15 因子准入:库里能评的基础因子一起过一遍,或者只评一个新公式。只读,不写库。

    python scripts/factor_admission.py --cache DIR [--staging DIR] --out x.json          # 全库
    python scripts/factor_admission.py --cache DIR --formula='Std($volume,20)/Mean($volume,20)' --qlib <数据目录>
    python scripts/factor_admission.py --snapshot x.json                                # 全库结果 → 因子页用的 services/factor_admission.json

最后一种只整理已有结果,不重算。因子页读的是跟着代码走的这份快照:只有我们自己算的统计,不含行情。

判定规则见 services/factor_admission.py,看结果之前已登记(SPEC)。只读到 2025-06-30,最终检验段(2025-07 起)不碰。
技术因子用 services/factor_panel.py 从 ArcticDB 行情现算(3 个进程,约 2 分钟),存到 --cache 目录,下次直接读。
F029 / F030(融资)只有 2026-06 以后的数据,评不了。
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
from services import factor_admission as fa  # noqa: E402

SPEC = {
    "name": "factor_admission", "version": 1,
    "question": "因子库里的基础因子,去掉互相重复的、单独没用的、没有增量的,还剩几个?",
    "universe": {"min_listed_days": 244, "drop_amount_frac": 0.2},
    "periods": {"train": ["2016-01-01", "2023-06-30"], "valid": ["2023-07-01", "2025-06-30"], "final": ["2025-07-01", None]},
    "horizon": 20,
    "primary_metric": "resid_ic_t",
    "rule": {"q": fa.Q_MAX, "t_valid": fa.T_VALID, "t_resid": fa.T_RESID, "same": fa.SAME, "red": fa.RED,
             "test": "每 5 个交易日一个信号日,20 日 Rank IC 的 NW t(滞后 3)。按训练段 |t| 从大到小排队:|IC| > 0.3 退回;和已收下的秩相关 > 0.7 算重复;"
             "训练段 BH q ≥ 0.10 或验证段反向 / t ≤ 1.645 算没用;对市值和已收下的因子回归后,训练段 t < 2 或验证段反向 / t ≤ 1.645 算没增量;都过才收下"},
    "seed": 7,
    "variants": {k: {"factor": k} for k in ["F009", "F010", "F011", "F012", "F013", "F014", "F016", "F017", "F018", "F019", "F020", "F021",
                                          "F022", "F023", "F024", "F025", "F026", "F027", "F028", "F031", "F032"]},
    "limits": ["谁先收下由训练段强弱决定,换个顺序剩下的名单会变", "验证段只有约 24 个不重叠的窗口",
               "F009 和 F020、F010 / F021 / F022 这几组本来就是同一件事的不同写法", "判定看排序能力,不看扣费后赚不赚钱",
               "F029 / F030 只有 2026-06 以后的数据,没评"],
}
STEP, LAG = 5, 3

# 合成因子的配方(factor_merge.py):4 个技术因子截面打分后相加。登记过的 187 个合成因子只是这一个配方、按天重复登记
MERGED = {
    "name": "factor_merged", "version": 1,
    "question": "把 20 日低波动、量比、RSI、均线金叉四个合成一个,比因子库里已收下的多出新东西吗?",
    "universe": SPEC["universe"], "periods": SPEC["periods"], "horizon": 20, "primary_metric": "resid_ic_t",
    "rule": {**{k: v for k, v in SPEC["rule"].items() if k != "test"},
             "test": "和 factor_admission v1 同一套判定,比较对象是它收下的 8 个因子。每个因子每天先变成标准分再加权"},
    "seed": 7,
    "variants": {"equal": {"weights": "四个都 +1"}, "ic_ir": {"weights": "训练段的 IC 均值 / 标准差,带正负号,之后不变"}},
    "limits": ["四个原料里有两个(20 日低波动、量比)本来就在收下的名单里", "rolling_optimal(只看最近一段定权重)没评"],
}
INPUTS = ("F010", "F011", "F012", "F013")


def merged(panels: dict, fwd: pd.DataFrame, train: list) -> dict[str, pd.DataFrame]:
    from services.factor_oos import daily_rank_ic

    z = {k: panels[k].sub(panels[k].mean(axis=1), axis=0).div(panels[k].std(axis=1), axis=0) for k in INPUTS}
    ic = {k: daily_rank_ic(panels[k].loc[train], fwd.loc[train]) for k in INPUTS}
    return {"equal": sum(z.values()), "ic_ir": sum(z[k] * float(ic[k].mean() / ic[k].std()) for k in INPUTS)}


# 给人看的名字
LABEL = {"F009": "20 日涨幅", "F010": "20 日低波动", "F011": "量比(5 日 ÷ 20 日)", "F012": "RSI 超买超卖", "F013": "均线金叉", "F014": "换手 ÷ 20 日平均",
         "F016": "60 日涨幅", "F017": "120 日涨幅", "F018": "250 日涨幅", "F019": "5 日跌幅", "F020": "20 日跌幅", "F021": "5 日低波动", "F022": "60 日低波动",
         "F023": "趋势强度 ADX", "F024": "5 日量价同步", "F025": "20 日量价同步", "F026": "120 日振幅变化", "F027": "开盘价和量反向", "F028": "放量下跌 / 缩量上涨",
         "F031": "均线金叉加趋势", "F032": "财报质量"}


def snapshot(d: dict) -> dict:
    """全库结果 → 页面要的几个数。IC 和 t 都按"该用的方向"翻成正的。"""
    out = []
    for k, r in d["results"].items():
        g, p = r.get("direction", 1), r.get("profile") or {}
        z = r.get("resid")
        out.append({
            "id": k, "name": LABEL[k], "verdict": r["verdict"], "direction": g,
            "ic": [round(r[s]["ic"] * g, 3) for s in ("train", "valid")], "t": [round(r[s]["t"] * g, 1) for s in ("train", "valid")],
            "resid_t": [round(z[s]["t"] * g, 1) for s in ("train", "valid")] if z else None,
            "nearest": r.get("nearest"), "nearest_name": LABEL.get(r.get("nearest")),
            "nearest_corr": round(r["nearest_corr"], 2) if r.get("nearest_corr") is not None else None,
            "tiers": p.get("quintile_ann_pct"), "turnover": p.get("top_turnover"), "net": p.get("top_net_ann_pct"),
            "horizons": [p["ic_by_horizon"][h] for h in ("5", "20", "60")] if p else None})
    return {"periods": d["periods"], "effective": round(d["effective"]["all"], 1), "factors": out,
            "rule": {"same": fa.SAME, "t_valid": fa.T_VALID, "t_resid": fa.T_RESID},
            "skipped": [{"id": "F029", "name": "融资 5 日变化"}, {"id": "F030", "name": "融资 20 日变化"}], "skipped_why": "只有 2026-06 以后的数据"}


def _chunk(job) -> pd.DataFrame:
    codes, start, end, dates, uri = job
    if uri:
        os.environ["AFR_ARCTIC_URI"] = uri
    from scripts.arctic_factor_backfill import load_inputs
    from services import arctic_store as st
    from services import factor_panel as fp

    p = fp.compute_panel(load_inputs(st.get_library(st.LIB_CN, create=False), start, end, codes=codes))
    p = p[p["trade_date"].isin(pd.DatetimeIndex(dates))]
    return p.astype({c: "float32" for c in fp.FACTOR_IDS})


def tech_panels(dates: list, codes: list, cache: Path) -> dict[str, pd.DataFrame]:
    """技术因子在信号日的值:{编号: 日期 × 6 位代码}。codes 是 ts_code。"""
    from services import factor_panel as fp

    f = cache / f"tech_{dates[0]}_{dates[-1]}_{len(dates)}.parquet"
    if not f.exists():
        lo = pd.Timestamp(dates[0]) - pd.Timedelta(days=420)
        jobs = [(codes[i:i + 300], lo, dates[-1], dates, os.getenv("AFR_ARCTIC_URI")) for i in range(0, len(codes), 300)]
        with ProcessPoolExecutor(3) as ex:
            pd.concat(ex.map(_chunk, jobs)).to_parquet(f, index=False)
    d = pd.read_parquet(f)
    d["code"], d["trade_date"] = d["code"].str[:6], d["trade_date"].dt.strftime("%Y-%m-%d")
    d = d.set_index(["trade_date", "code"])
    return {k: d[k].unstack() for k in fp.FACTOR_IDS}


def formula_panel(expr: str, provider: str, dates: list) -> pd.DataFrame:
    from qlib.data import D

    from services import qlib_bridge
    from services.expr_check import check, to_qlib

    q = to_qlib(expr)
    r = check(q)
    if r.errors:
        raise SystemExit(f"公式有问题:{';'.join(r.errors)}")
    qlib_bridge.init(provider)
    d = D.features(D.instruments("all"), [q], dates[0], dates[-1]).iloc[:, 0].unstack(level="instrument")
    d.index, d.columns = pd.DatetimeIndex(d.index).strftime("%Y-%m-%d"), [str(c)[-6:] for c in d.columns]
    return d.reindex(index=dates)


def main(argv=None) -> int:
    from services import d2_eval as de
    from services.study_inputs import load

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--cache", type=Path, help="中间结果放哪")
    ap.add_argument("--snapshot", type=Path, help="只把这份全库结果整理成页面用的快照")
    ap.add_argument("--staging")
    ap.add_argument("--out", type=Path)
    ap.add_argument("--merged", action="store_true", help="评合成因子的配方(MERGED)")
    ap.add_argument("--formula", help="只评这一个公式,和快照里已收下的因子比")
    ap.add_argument("--qlib", help="qlib 数据目录(--formula 用)")
    a = ap.parse_args(argv)
    if a.snapshot:
        fa.PATH.write_text(json.dumps(snapshot(json.loads(a.snapshot.read_text())), ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        print(f"已写 {fa.PATH.name}")
        return 0
    if not a.cache:
        ap.error("要给 --cache")
    if a.formula and not a.qlib:
        ap.error("--formula 要同时给 --qlib")
    t0, P = time.time(), SPEC["periods"]
    s = load(P["train"][0], P["valid"][1], step=STEP, staging=a.staging, tail_days=0)
    days = list(s.close.index)
    seg = {}
    for g in ("train", "valid"):                                    # 前瞻收益要整段落在本段里
        lo, hi = P[g]
        seg[g] = [d for d in s.dates if lo <= d and days.index(d) + 21 < len(days) and days[days.index(d) + 21] <= hi]
    dates = seg["train"] + seg["valid"]
    mask = s.pool.mask.reindex(index=dates)
    fwd = {h: de.forward_returns(s.close, h, 1).reindex(index=dates).where(mask) for h in (5, 20, 60)}
    size = s.basic["total_mv"].reindex(index=dates).where(mask)
    print(f"训练 {len(seg['train'])} 个信号日,验证 {len(seg['valid'])} 个;股票池中位数 {int(mask.sum(axis=1).median())};{time.time() - t0:.0f} 秒", flush=True)

    from services import arctic_store as st
    codes = sorted(st.read_panel(st.DAILY, P["train"][0], P["valid"][1], columns=["close"], lib=st.get_library(st.LIB_CN, create=False))
                   .index.get_level_values("ts_code").unique())
    panels = tech_panels(dates, codes, a.cache)
    qf = a.cache / f"f032_{dates[0]}_{dates[-1]}_{len(dates)}.parquet"
    if not qf.exists():
        from services.quality_factor import for_days
        for_days(dates, staging=a.staging).to_parquet(qf)
    panels["F032"] = pd.read_parquet(qf)
    panels = {k: v.reindex(index=dates, columns=mask.columns).where(mask).replace([np.inf, -np.inf], np.nan) for k, v in panels.items()}
    print(f"因子值备齐,{time.time() - t0:.0f} 秒", flush=True)

    kept = [f["id"] for f in json.loads(fa.PATH.read_text(encoding="utf-8"))["factors"] if f["verdict"] == "收下"] if a.formula or a.merged else []
    if a.merged:
        new = merged(panels, fwd[20], seg["train"])
        res = {}
        for k, x in new.items():                                    # 两种权重是同一件事的两种写法,各自和库里比,不互相比
            res[k] = fa.judge({k: x}, fwd[20], seg["train"], seg["valid"], LAG, size=size, admitted={j: panels[j] for j in kept})[k]
            res[k]["profile"] = fa.profile(x, fwd, dates, res[k]["direction"], STEP)
            print(k, json.dumps(res[k], ensure_ascii=False, default=float))
        if a.out:
            a.out.write_text(json.dumps({"spec": MERGED, "results": res}, ensure_ascii=False, indent=1, default=float) + "\n")
        return 0
    if a.formula:
        x = formula_panel(a.formula, a.qlib, dates).reindex(columns=mask.columns).where(mask)
        r = fa.judge({"新因子": x}, fwd[20], seg["train"], seg["valid"], LAG, size=size, admitted={k: panels[k] for k in kept})["新因子"]
        if r["verdict"] != "数据不够":
            r["profile"] = fa.profile(x, fwd, dates, r["direction"], STEP)
        print(json.dumps(r, ensure_ascii=False, indent=1, default=float))
        return 0

    res = fa.judge(panels, fwd[20], seg["train"], seg["valid"], LAG, size=size)
    corr = fa.corr_matrix(panels, seg["train"])
    for k, r in res.items():
        if r["verdict"] != "数据不够":
            r["profile"] = fa.profile(panels[k], fwd, dates, r["direction"], STEP)
    keep = [k for k, r in res.items() if r["verdict"] == "收下"]
    out = {"spec": SPEC, "periods": {g: [d[0], d[-1], len(d)] for g, d in seg.items()}, "meta": s.meta, "results": res,
           "random_ic_sd": fa.random_ic_sd(mask.loc[seg["train"]], fwd[20].loc[seg["train"]], n=30),
           "effective": {"all": fa.effective_count(corr), "n": len(corr), "kept": len(keep)},
           "corr": {k: {j: round(float(corr.loc[k, j]), 3) for j in corr} for k in corr}}
    if a.out:
        a.out.write_text(json.dumps(out, ensure_ascii=False, indent=1, default=float) + "\n")
    for k, r in res.items():
        z = r.get("resid")
        print(k, r["verdict"], r.get("flag", ""), f"IC {r['train']['ic']:+.3f}(t{r['train']['t']:.1f}) / {r['valid']['ic']:+.3f}(t{r['valid']['t']:.1f})",
              f"q {r.get('q', float('nan')):.4f}", f"最像 {r.get('nearest')} {r.get('nearest_corr') or 0:+.2f}",
              f"剩余 t {z['train']['t']:.1f} / {z['valid']['t']:.1f}" if z else "", json.dumps(r.get("profile"), ensure_ascii=False))
    print(f"收下 {keep};有效独立因子数 {out['effective']['all']:.1f} / {len(corr)};随机因子 IC 标准差 {out['random_ic_sd']:.4f};{time.time() - t0:.0f} 秒")
    return 0


if __name__ == "__main__":
    sys.exit(main())
