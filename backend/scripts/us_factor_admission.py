#!/usr/bin/env python3
"""D1 第一批:美股价量因子过 D15 准入。只读,不写库;只读到 2025-06-30,最终检验段不碰。

    python scripts/us_factor_admission.py --uri lmdb://<目录>?map_size=4GB --out x.json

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


def study(p: uf.Panel) -> dict:
    P, days = SPEC["periods"], p.close.index
    seg = {}
    for g in ("train", "valid"):                                    # 前瞻收益要整段落在本段里
        lo, hi = (pd.Timestamp(x) for x in P[g])
        inside = [i for i, d in enumerate(days) if d >= lo and i + 21 < len(days) and days[i + 21] <= hi]
        seg[g] = [days[i] for i in inside[::STEP]]
    dates = seg["train"] + seg["valid"]
    mask = uf.pool(p).reindex(index=dates)
    fwd = {h: uf.forward_returns(p, h).reindex(index=dates).where(mask) for h in (5, 20, 60)}
    at = lambda x: x.reindex(index=dates).where(mask).replace([np.inf, -np.inf], np.nan)  # noqa: E731
    panels = {k: at(v) for k, v in uf.compute(p).items()}
    size = at(uf.size_proxy(p))
    res = fa.judge(panels, fwd[20], seg["train"], seg["valid"], LAG, size=size, min_stocks=MIN_STOCKS)
    # 查有没有用到未来:截到某一天重算,当天的值必须一样
    leak = []
    for d in (seg["train"][len(seg["train"]) // 2], seg["valid"][len(seg["valid"]) // 2]):
        part = uf.compute(p.until(d))
        leak += [f"{k}@{d:%Y-%m-%d}" for k in panels if not np.allclose(part[k].loc[d].where(mask.loc[d]), panels[k].loc[d], equal_nan=True, rtol=1e-6)]
    corr = fa.corr_matrix(panels, seg["train"])
    for k, r in res.items():
        r["name"], r["expected"] = uf.FACTORS[k]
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
    ap.add_argument("--out", type=Path)
    a = ap.parse_args(argv)
    t0 = time.time()
    out = study(uf.load("2015-01-01", SPEC["periods"]["valid"][1], st.get_library(st.LIB_US, uri=a.uri, create=False)))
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
