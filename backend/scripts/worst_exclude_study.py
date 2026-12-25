#!/usr/bin/env python3
"""两个"不买"条件:财报质量最差的两成、近 20 日涨得最多的 5%。选股前先去掉,已有策略和整个股票池会不会多赚?(只读,不写库)

    python scripts/worst_exclude_study.py --cache DIR --staging DIR [--out x.json]

规则在看结果之前登记(SPEC)。只读到 2025-06-30。--cache 和 strategy_checkup.py 共用;质量分第一次算约一分钟,之后直接读。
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
from scripts import forecast_exclude_study as fx  # noqa: E402
from scripts import strategy_checkup as ck  # noqa: E402
from scripts.strategy_variants import BOOKS, POOL, Books, blocked_share, compare, cut  # noqa: E402
from services import strategy_checkup as sc  # noqa: E402

CHASE = ("momentum", "sector_rotation")
SPEC = {
    "name": "worst_exclude", "version": 1,
    "question": "选股前先去掉财报质量最差的两成、或近 20 日涨得最多的 5%,扣掉费用后,已有策略和整个股票池平均买会不会比不去掉时多赚?",
    "universe": {"min_listed_days": 244, "drop_amount_frac": 0.2},
    "periods": {"train": ["2016-07-01", "2023-06-30"], "valid": ["2023-07-01", "2025-06-30"], "final": ["2025-07-01", None]},
    "horizon": 20, "primary_metric": "diff_t",
    "flag": {"quality": "质量合成分(F032 的公式)每 5 个交易日算一次、沿用到下次;在当天股票池里排最后 20% 的不买,没有分的(金融股等)照买", "rise": "近 20 日涨幅在当天股票池里排最前 5% 的不买"},
    "targets": {"策略平均": "7 个只靠行情的策略每天的差取平均;带涨幅条件的两种做法不算动量、行业轮动(它们专买涨得多的,去掉等于换了策略)", "股票池": "整个股票池平均买,每 20 个交易日重新平均,扣费,4 个开始日"},
    "rule": {"q": 0.10, "t_valid": 1.645,
             "test": "每天 去掉后的净收益 − 不去掉的净收益,Newey-West t(滞后 20)。3 种做法 × 2 个对象一起做 BH。一个对象通过 = 训练段平均差大于 0 且 q < 0.10,验证段平均差大于 0 且 t > 1.645。"
                     "策略平均通过 = 收下;只有股票池通过 = 只在大范围分散时有用;都不过 = 没过"},
    "seed": 7,
    "variants": {"质量最差两成": ["quality"], "涨最多的5%": ["rise"], "两个都去": ["quality", "rise"]},
    "diagnostics": ["不参与判定:每个策略各自的差(动量、行业轮动也列出来)", "不参与判定:只按 5 个质量指标有值的公司算,被去掉的占股票池多少"],
    "limits": ["质量条件的线索来自 12/10 的研究(2016 年起的同一段数据),不是独立证据", "策略只买 5–10 只,差别小不等于没用", "没测 V5 评分类策略和海龟"],
}


def worst(x: np.ndarray, pool: np.ndarray, frac: float) -> np.ndarray:
    """当天股票池里有值的,值最小的 frac → True。"""
    v = pd.DataFrame(np.where(pool, x, np.nan))
    return (v.rank(axis=1, pct=True) <= frac).to_numpy()


def quality(m: sc.Market, first: int, staging: str, cache: Path) -> np.ndarray:
    """→ 日期 × 代码 的质量合成分,每 5 个交易日算一次、往后沿用 5 天。"""
    f = cache / f"quality_{m.days[first]}_{m.days[-1]}.parquet"
    if not f.exists():
        from services import quality_factor as qf

        qf.for_days(m.days[first - 1::5], staging=staging).to_parquet(f)
    return pd.read_parquet(f).reindex(index=m.days, columns=m.codes).ffill(limit=5).to_numpy(float)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--cache", type=Path, required=True)
    ap.add_argument("--staging", required=True)
    ap.add_argument("--out", type=Path)
    a = ap.parse_args(argv)
    t0, P = time.time(), SPEC["periods"]
    m, sig, _, first, meta = ck.load_all(a.staging, a.cache)
    days = np.array(m.days)
    seg = {g: (days >= P[g][0]) & (days <= P[g][1]) for g in ("train", "valid")}
    rise = np.full(m.close.shape, np.nan)
    rise[20:] = m.close[20:] / m.close[:-20] - 1
    flag = {"quality": worst(quality(m, first, a.staging, a.cache), m.pool, 0.2), "rise": worst(-rise, m.pool, 0.05)}
    print(f"数据 {time.time() - t0:.0f} 秒", flush=True)
    bk = Books(m, sig, first, SPEC["seed"])
    base = {k: bk.run(k) for k in bk.plan}
    out: dict = {"spec": SPEC, "meta": meta, "results": {}}
    for name, use in SPEC["variants"].items():
        block = np.logical_or.reduce([flag[u] for u in use])
        alt = {k: bk.run(k, lambda x: np.where(block, np.nan, x))[0] for k in bk.plan}
        each = {k: {g: compare(cut(alt[k], q), cut(base[k][0], q)) for g, q in seg.items()} for k in bk.plan}
        for k in BOOKS:
            each[k] |= {"picks_blocked_pct": blocked_share(days, P["train"][0], base[k][1], block), "after_ann_pct": {g: sc.summary(cut(alt[k], q), cut(base[POOL][0], q))["ann_pct"] for g, q in seg.items()}}
        inn = [k for k in BOOKS if "rise" not in use or k not in CHASE]
        avg = {g: compare(np.mean([cut(alt[k], q) for k in inn], axis=0), np.mean([cut(base[k][0], q) for k in inn], axis=0)) for g, q in seg.items()}
        dd = {g: [sc.summary(cut(x, q), cut(base[POOL][0], q))["max_dd_pct"] for x in (base[POOL][0], alt[POOL])] for g, q in seg.items()}
        out["results"][name] = {"策略平均": avg, "股票池": each.pop(POOL), "each": each, "averaged": inn, "pool_max_dd_before_after": dd,
                                "pool_blocked_pct": {g: round(100 * float((block & m.pool)[q].sum() / m.pool[q].sum()), 1) for g, q in seg.items()}}
    fx.judge(out["results"], SPEC["rule"])
    for k, r in out["results"].items():
        print(k, json.dumps(r, ensure_ascii=False))
    if a.out:
        a.out.write_text(json.dumps(out, ensure_ascii=False, indent=1, default=float) + "\n", encoding="utf-8")
    print(f"{time.time() - t0:.0f} 秒")
    return 0


if __name__ == "__main__":
    sys.exit(main())
