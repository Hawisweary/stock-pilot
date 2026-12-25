#!/usr/bin/env python3
"""D23 晚一天成交的代价:同一个信号晚 1 / 2 / 5 个交易日才执行,一年少赚多少?(只读,不写库)

    python scripts/delay_cost_study.py --cache DIR --staging DIR [--out x.json]

正常:收盘后出名单,次日开盘成交。晚 k 天:用 k 天前收盘的名单,别的都一样(调仓日、费用、涨跌停、开始日、同分的先后)。
这是量数,不是选策略:没有"通过",只分"怕晚 / 看不出 / 晚了反而好"。规则在看结果之前登记(SPEC)。只读到 2025-06-30。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import strategy_checkup as ck  # noqa: E402
from scripts.strategy_variants import POOL, Books, compare, cut  # noqa: E402
from scripts.worst_exclude_study import quality  # noqa: E402
from services import strategy_checkup as sc  # noqa: E402

SPEC = {
    "name": "delay_cost", "version": 1,
    "question": "同一个信号晚 1、2、5 个交易日执行,扣费后一年少赚多少?哪类策略最怕晚?",
    "universe": {"min_listed_days": 244, "drop_amount_frac": 0.2},
    "periods": {"train": ["2016-07-01", "2023-06-30"], "valid": ["2023-07-01", "2025-06-30"], "final": ["2025-07-01", None]},
    "horizon": 5, "primary_metric": "diff_t",
    "books": "strategy_checkup 的 7 个策略(默认只数和调仓频率)+ 财报质量分最高的 50 只、每月换(代表基本面类)",
    "rule": {"alpha": 0.05, "test": "每天 晚的净收益 − 正常的净收益,Newey-West t(滞后 20)。只对晚 1 天下结论:8 个策略双侧 p 做 Holm 校正,训练段校正后 p < 0.05 且验证段方向相同 = 怕晚(差小于 0)或 晚了反而好(差大于 0);其余 = 看不出"},
    "seed": 7,
    "variants": {"晚1天": {"k": 1}, "晚2天": {"k": 2}, "晚5天": {"k": 5}},
    "diagnostics": ["不参与判定:不按调仓日,信号出来后第 1–5 天每天的超额(开盘到开盘),看收益集中在哪几天"],
    "limits": ["每周换的策略晚 5 天 = 用上一周的名单", "只比较开盘成交;当天收盘前就能知道信号的做法没测", "模拟盘真实成交和回测假设的差距是 D23 的另一半,要等主机攒够 12/5 修复之后的成交"],
}


def late(scores: np.ndarray, k: int) -> np.ndarray:
    """晚 k 天才用上:第 t 行换成第 t − k 行的分。"""
    out = np.full_like(scores, np.nan)
    out[k:] = scores[:-k] if k else scores
    return out


def holm(p: dict) -> dict:
    run, out = 0.0, {}
    for i, k in enumerate(sorted(p, key=p.get)):
        run = max(run, min(1.0, p[k] * (len(p) - i)))
        out[k] = run
    return out


def decide(res: dict, alpha: float) -> None:
    """res[策略]["晚1天"][段] → 就地加 p_holm、verdict。"""
    from scipy.stats import norm

    p = holm({k: float(2 * norm.sf(abs(r["晚1天"]["train"]["t"]))) for k, r in res.items()})
    for k, r in res.items():
        a, b = r["晚1天"]["train"]["diff_ann_pct"], r["晚1天"]["valid"]["diff_ann_pct"]
        r["p_holm"] = round(p[k], 4)
        r["verdict"] = "看不出" if p[k] >= alpha or a * b <= 0 else "怕晚" if a < 0 else "晚了反而好"


def decay(m: sc.Market, books: list, q: np.ndarray, hold: int = 5) -> list:
    """每次买的那些,成交后第 1…hold 天各比股票池多赚多少(%,开盘到开盘,不含费用)。"""
    r = np.full(m.open.shape, np.nan)
    r[:-1] = m.open[1:] / m.open[:-1] - 1
    ok = np.where(m.pool, r, np.nan)
    ex = r - np.nanmean(ok, axis=1, keepdims=True, where=np.isfinite(ok))
    rows = [[ex[t + i, cs].mean() for i in range(hold)] for b in books for t, cs in b["picks"] if len(cs) and t + hold < len(m.days) and q[t] and q[t + hold]]
    return [round(float(x) * 100, 3) for x in np.nanmean(rows, axis=0)]


def main(argv=None) -> int:
    import warnings

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--cache", type=Path, required=True)
    ap.add_argument("--staging", required=True)
    ap.add_argument("--out", type=Path)
    a = ap.parse_args(argv)
    t0, P = time.time(), SPEC["periods"]
    m, sig, _, first, meta = ck.load_all(a.staging, a.cache)
    days = np.array(m.days)
    seg = {g: (days >= P[g][0]) & (days <= P[g][1]) for g in ("train", "valid")}
    bk = Books(m, sig, first, SPEC["seed"], {"质量前50": (quality(m, first, a.staging, a.cache), 50, 20)})
    res: dict = {}
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        pool = bk.run(POOL)[0]
        for k in bk.plan:
            if k == POOL:
                continue
            base, books = bk.run(k)
            res[k] = {"正常": {g: sc.summary(cut(base, q), cut(pool, q)) for g, q in seg.items()}, "turnover": round(float(np.mean([b["turnover"] for b in books])), 1),
                      "first_days_pct": {g: decay(m, books, q) for g, q in seg.items()}}
            for v, c in SPEC["variants"].items():
                x = bk.run(k, lambda s: late(s, c["k"]))[0]
                res[k][v] = {g: compare(cut(x, q), cut(base, q)) for g, q in seg.items()}
    decide(res, SPEC["rule"]["alpha"])
    for k, r in res.items():
        print(k, json.dumps(r, ensure_ascii=False))
    if a.out:
        a.out.write_text(json.dumps({"spec": SPEC, "meta": meta, "results": res}, ensure_ascii=False, indent=1, default=float) + "\n", encoding="utf-8")
    print(f"{time.time() - t0:.0f} 秒")
    return 0


if __name__ == "__main__":
    sys.exit(main())
