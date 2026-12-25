#!/usr/bin/env python3
"""D1:美股因子过 D15 准入。只读,不写库;行情只读到 2025-06-30,最终检验段不碰。

    python scripts/us_factor_admission.py --uri lmdb://<目录>?map_size=4GB --out x.json                      # 第一批:价量
    python scripts/us_factor_admission.py --set fund --sec data/staging/us/sec --uri … --out y.json          # 第二批:财报

判定规则和 A 股同一套(services/factor_admission.py)。SPEC 要先登记到试验账本再跑。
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
from services import factor_admission as fa  # noqa: E402
from services import us_factors as uf  # noqa: E402
from services import us_fundamentals as ff  # noqa: E402

STEP, LAG, MIN_STOCKS, COST_BPS = 5, 3, 300, 20.0
SPEC = {
    "name": "us_factor_admission", "version": 1,
    "question": "标普 500 里,13 个只靠行情的经典因子,去掉互相重复的、单独没用的、没有增量的,还剩几个?",
    "universe": {"index": "sp500_historical", "min_history": uf.MIN_HISTORY},
    "periods": {"train": ["2016-01-01", "2023-06-30"], "valid": ["2023-07-01", "2025-06-30"], "final": ["2025-07-01", None]},
    "horizon": 20,
    "primary_metric": "resid_ic_t",
    "rule": {"q": fa.Q_MAX, "t_valid": fa.T_VALID, "t_resid": fa.T_RESID, "same": fa.SAME, "red": fa.RED, "min_stocks": MIN_STOCKS,
             "test": "和 A 股 factor_admission v1 同一套判定。每 5 个交易日一个信号日,次日收盘买,20 日 Rank IC 的 NW t(滞后 3);"
                     "没有市值数据,回归时去掉的是 60 日平均成交额;退市 / 被收购的按最后收盘价算"},
    "seed": 7,
    "variants": {k: {"factor": k, "expected_direction": d} for k, (_, d) in uf.FACTORS.items()},
    "limits": ["缺约 3% 的历史成分行情,包括 SIVB、FRC、SBNY 这类倒闭的银行,结果偏乐观", "没有市值、盈利收益率(要 SEC 财报)",
               "标普 500 是大公司,学术文献里的结论多半来自全市场,小公司里更强", "训练段前一年要拿来攒历史,2016 年信号的回看窗口从 2015-01 开始",
               "判定看排序能力,不看扣费后赚不赚钱"],
}


SPEC_FUND = {
    **SPEC, "name": "us_factor_admission_fund", "version": 1,
    "question": "标普 500 里,15 个财报类经典因子(价值、质量、成长、投资、股本变化、规模),过同一套准入还剩几个?",
    "rule": {**SPEC["rule"], "test": SPEC["rule"]["test"] + ";财报用首次公布的值,申报日的下一个交易日起可用;银行、券商、保险不算毛利、应计和现金流类"},
    "variants": {k: {"factor": k, "expected_direction": d} for k, (_, d) in ff.FACTORS.items()},
    "limits": [x for x in SPEC["limits"] if "SEC 财报" not in x] + [
        "行业用 SEC 现在登记的行业代码前两位,不是历史行业", "只用机器可读财报里的合计数,多类股票的公司股本用摊薄加权股数代替",
        "FRC、SBNY 不向 SEC 申报,没有财报"],
}


SPEC_A158 = {
    **SPEC, "name": "us_alpha158_admission", "version": 1,
    "question": "标普 500 里,qlib Alpha158 的 157 个量价特征(没有成交均价,去掉 VWAP0),一个个过同一套准入还剩几个?",
    "variants": {"all157": {"features": "qlib 0.9.7 Alpha158 去掉 VWAP0", "expected_direction": None}},
    "limits": SPEC["limits"] + ["157 个一起校正,单个特征要很强才能过", "很多特征只是同一个量换了窗口,靠'重复'一步去掉"],
}


def a158_panels(folder: Path, dates) -> dict:
    """只取信号日。→ {特征名: 日期 × 股票}"""
    x = pd.concat([pd.read_parquet(f, filters=[("trade_date", "in", list(dates))]) for f in sorted((folder / "feat").glob("part_*.parquet"))])
    u = x.unstack("ts_code")
    return {c: u[c].astype("float64") for c in x.columns}


def signal_days(days: pd.DatetimeIndex, spec: dict) -> dict:
    """两段各自的信号日:每 STEP 天一个,前瞻收益要整段落在本段里。"""
    seg = {}
    for g in ("train", "valid"):
        lo, hi = (pd.Timestamp(x) for x in spec["periods"][g])
        inside = [i for i, d in enumerate(days) if d >= lo and i + 21 < len(days) and days[i + 21] <= hi]
        seg[g] = [days[i] for i in inside[::STEP]]
    return seg


def _company(job) -> tuple:
    from services import us_sec

    inst, files, sub, split, dates = job
    fs = [us_sec.read_gz(f) for f in files if f.exists()]
    sic = (us_sec.read_gz(sub).get("sic") or 0) if sub.exists() else 0
    return inst, (ff.company(fs, split, dates) if fs else None), int(sic)


def fund_panels(p: uf.Panel, lib, sec_dir: Path, workers: int = 4) -> tuple[dict, dict]:
    """→ (因子, 覆盖说明)。只在信号日上算。"""
    from concurrent.futures import ProcessPoolExecutor

    from services import arctic_store as st

    cm = json.loads((sec_dir / "cik_map.json").read_text())
    d = st.read_panel(st.DAILY, None, p.close.index[-1], columns=["close", "split"], lib=lib)
    sp, px = d["split"].unstack("ts_code"), d["close"].unstack("ts_code")
    dates = p.close.index[p.close.index >= pd.Timestamp(SPEC["periods"]["train"][0])]
    f = lambda k, c: sec_dir / k / f"{c:010d}.json.gz"  # noqa: E731
    jobs = [(i, [f("facts", c) for c in cs], f("submissions", cs[0]), sp[i].dropna(), dates) for i, cs in cm.items() if i in sp]
    with ProcessPoolExecutor(workers) as ex:
        got = list(ex.map(_company, jobs, chunksize=8))
    sic = pd.Series({i: s for i, _, s in got})
    ok = {i: v for i, v, _ in got if v}
    raw = {k: pd.DataFrame({i: v[k] for i, v in ok.items()}, index=dates).reindex(columns=px.columns) for k in next(iter(ok.values()))}
    later = pd.DataFrame({i: (x := ff.share_split(sp[i].dropna())[::-1].cumprod()[::-1]) / ff.share_split(sp[i].dropna()) for i in px.columns})
    now = (px / later.reindex(index=px.index)).reindex(index=dates)
    return ff.factors(raw, now, sic, uf.pool(p).reindex(index=dates)), {"companies": len(ok), "no_facts": sorted(set(px.columns) - set(ok))}


def study(p: uf.Panel, SPEC: dict = SPEC, given: dict | None = None, names: dict = uf.FACTORS) -> dict:
    """given:算好的因子面板(财报类);不给就从行情算,并做截断重算的未来数据检查。"""
    seg = signal_days(p.close.index, SPEC)
    dates = seg["train"] + seg["valid"]
    mask = uf.pool(p).reindex(index=dates)
    fwd = {h: uf.forward_returns(p, h).reindex(index=dates).where(mask) for h in (5, 20, 60)}
    at = lambda x: x.reindex(index=dates).where(mask).replace([np.inf, -np.inf], np.nan)  # noqa: E731
    panels = {k: at(v) for k, v in (given or uf.compute(p)).items()}
    size = at(uf.size_proxy(p))
    res = fa.judge(panels, fwd[20], seg["train"], seg["valid"], LAG, size=size, min_stocks=MIN_STOCKS)
    # 查有没有用到未来:截到某一天重算,当天的值必须一样
    leak = []
    for d in (() if given else (seg["train"][len(seg["train"]) // 2], seg["valid"][len(seg["valid"]) // 2])):
        part = uf.compute(p.until(d))
        leak += [f"{k}@{d:%Y-%m-%d}" for k in panels if not np.allclose(part[k].loc[d].where(mask.loc[d]), panels[k].loc[d], equal_nan=True, rtol=1e-6)]
    corr = fa.corr_matrix(panels, seg["train"])
    for k, r in res.items():
        r["name"], r["expected"] = names.get(k, (k, None))
        if r["verdict"] != "数据不够":
            r["profile"] = fa.profile(panels[k], fwd, dates, r["direction"], STEP, COST_BPS, 252)
    return {"spec": SPEC, "periods": {g: [str(d[0].date()), str(d[-1].date()), len(d)] for g, d in seg.items()},
            "pool_median": int(mask.sum(axis=1).median()), "lookahead": leak, "results": res,
            "random_ic_sd": fa.random_ic_sd(mask.loc[seg["train"]], fwd[20].loc[seg["train"]], n=30),
            "effective": {"all": fa.effective_count(corr), "n": len(corr)},
            "corr": {k: {j: round(float(corr.loc[k, j]), 3) for j in corr} for k in corr}}


def main(argv=None) -> int:
    from services import arctic_store as st

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--uri", help="美股库地址,默认 config.ARCTIC_URI")
    ap.add_argument("--set", choices=["price", "fund", "a158"], default="price")
    ap.add_argument("--sec", type=Path, help="SEC 财报目录(--set fund)")
    ap.add_argument("--features", type=Path, help="us_alpha158_features.py 的输出目录(--set a158)")
    ap.add_argument("--out", type=Path)
    a = ap.parse_args(argv)
    t0 = time.time()
    lib = st.get_library(st.LIB_US, uri=a.uri, create=False)
    p = uf.load("2015-01-01", SPEC["periods"]["valid"][1], lib)
    if a.set == "fund":
        given, cov = fund_panels(p, lib, a.sec)
        out = {**study(p, SPEC_FUND, given, ff.FACTORS), "coverage": cov}
        print(f"有财报的 {cov['companies']} 只;没有的 {len(cov['no_facts'])}:{cov['no_facts']}")
    elif a.set == "a158":
        seg = signal_days(p.close.index, SPEC_A158)
        out = study(p, SPEC_A158, a158_panels(a.features, seg["train"] + seg["valid"]), {})
    else:
        out = study(p)
    if a.out:
        a.out.write_text(json.dumps(out, ensure_ascii=False, indent=1, default=float) + "\n")
    print(f"信号日 {out['periods']};股票池中位数 {out['pool_median']};用到未来的:{out['lookahead'] or '没有'}")
    for k, r in out["results"].items():
        z, q = r.get("resid"), r.get("profile") or {}
        print(k, r["name"], r["verdict"], r.get("flag", ""), f"方向 {r.get('direction')}(文献 {r['expected']})",
              f"IC {r['train']['ic']:+.3f}(t{r['train']['t']:.1f}) / {r['valid']['ic']:+.3f}(t{r['valid']['t']:.1f})", f"q {r.get('q', float('nan')):.3f}",
              f"最像 {r.get('nearest')} {r.get('nearest_corr') or 0:+.2f}", f"剩余 t {z['train']['t']:.1f} / {z['valid']['t']:.1f}" if z else "",
              f"五档 {q.get('quintile_ann_pct')} 换手 {q.get('top_turnover')} 扣费 {q.get('top_net_ann_pct')}")
    print(f"有效独立因子数 {out['effective']['all']:.1f} / {out['effective']['n']};随机因子 IC 标准差 {out['random_ic_sd']:.4f};{time.time() - t0:.0f} 秒")
    return 0


if __name__ == "__main__":
    sys.exit(main())
