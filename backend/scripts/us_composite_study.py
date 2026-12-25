#!/usr/bin/env python3
"""D1 第三批:美股多因子合成。每年滚动重训,只预测没见过的年份;行情只到 2025-06-30,最终检验段不碰。只读,不写库。

    python scripts/us_composite_study.py --uri lmdb://<美股库> --sec data/staging/us/sec --features data/experiments/us_alpha158 --out x.json

7 种做法:按大类等权(方向按文献,不训练),岭回归和 LightGBM 各配三组输入(28 个经典因子 / Alpha158 / 全部)。
输入一律换成当天股票池里的排名,没有"用未来数据拟合标准化参数"的问题。SPEC 先登记再跑。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import norm

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import us_factor_admission as ad  # noqa: E402
from services import d2_eval as de  # noqa: E402
from services import factor_admission as fa  # noqa: E402
from services import us_factors as uf  # noqa: E402
from services import us_fundamentals as ff  # noqa: E402
from services.factor_oos import daily_rank_ic  # noqa: E402

H, GAP, FIRST, SEEDS = 20, 22, 2019, (7, 17, 27)
# 大类 → 因子(前面带 - 的反过来用);方向按文献,不看我们自己的结果
THEMES = {
    "价值": ["UF01", "UF02", "UF03", "UF04", "UF05"], "质量": ["UF06", "UF07", "UF10", "-UF08"], "成长": ["UF11", "UF13"],
    "投资": ["-UF09", "-UF12"], "动量": ["US03", "US04", "US05", "US13"], "反转": ["-US01", "-US02"],
    "低波动": ["-US06", "-US07", "-US08", "-US09", "-US10"], "规模": ["UF14", "US12"],
}
# qlib 官方 Alpha158 示例的参数,不调
LGB = {"objective": "mse", "colsample_bytree": 0.8879, "learning_rate": 0.2, "subsample": 0.8789, "lambda_l1": 205.6999, "lambda_l2": 580.9768,
       "max_depth": 8, "num_leaves": 210, "num_threads": 6, "deterministic": True, "force_row_wise": True, "verbosity": -1}
RIDGE = (1e3, 1e4, 1e5, 1e6)
VARIANTS = {"大类等权": ("theme", None), "岭回归·经典": ("ridge", "classic"), "岭回归·Alpha158": ("ridge", "a158"), "岭回归·全部": ("ridge", "all"),
            "LightGBM·经典": ("lgb", "classic"), "LightGBM·Alpha158": ("lgb", "a158"), "LightGBM·全部": ("lgb", "all")}
SPEC = {
    "name": "us_composite", "version": 1,
    "question": "标普 500 里,单个都不过关的因子合起来,每年滚动重训、只预测没见过的年份,排序能力和扣成本收益够不够用?",
    "universe": ad.SPEC["universe"],
    "periods": {"train": [f"{FIRST}-01-01", "2023-06-30"], "valid": ["2023-07-01", "2025-06-30"], "final": ["2025-07-01", None]},
    "horizon": H, "primary_metric": "ic_t",
    "rule": {"text": "收下 = 第一段 IC 为正且 7 种一起校正后 q < 0.10,验证段 IC 为正且 t > 1.645;并且预测最好的五分之一、扣成本后相对股票池等权,"
                     "两段都为正且第一段 t ≥ 2。只满足前半句的记'只会排序'",
             "signal": "每 5 个交易日一个信号日,次日收盘买,持有 20 个交易日;NW 滞后 3;成本来回 20 个基点 × 换手",
             "train": f"预测第 Y 年只用 Y 年以前的行情和标签,从 2016 年起扩展窗口,首个预测年 {FIRST};最后一年做内部验证(中间隔 {GAP} 天)定轮数 / 正则强度,再在整个窗口重训",
             "label": "20 日收益在当天股票池里的排名", "lgb": LGB, "seeds": SEEDS, "ridge": RIDGE, "themes": THEMES},
    "seed": SEEDS[0],
    "variants": {k: {"model": m, "inputs": x} for k, (m, x) in VARIANTS.items()},
    "limits": ad.SPEC_FUND["limits"] + ["28 个经典因子在 2016–2025-06 的单独表现已经看过,大类划分和方向按文献定,没有按结果改;但不能说完全没受影响",
                                        "首个预测年只有 3 年训练数据,偏少"],
}


def pct(x: pd.DataFrame, pool: pd.DataFrame) -> pd.DataFrame:
    return (x.where(pool).rank(axis=1, pct=True) - 0.5).astype("float32")


def theme_score(ranks: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """大类内平均、大类间平均;至少要有 4 个大类有数。"""
    out = []
    for ks in THEMES.values():
        m = np.stack([(-1 if k[0] == "-" else 1) * ranks[k.lstrip("-")].to_numpy() for k in ks])
        n = (~np.isnan(m)).sum(0)
        out.append(np.where(n > 0, np.nansum(m, 0) / np.maximum(n, 1), np.nan))
    m = np.stack(out)
    n = (~np.isnan(m)).sum(0)
    any_ = next(iter(ranks.values()))
    return pd.DataFrame(np.where(n >= 4, np.nansum(m, 0) / np.maximum(n, 1), np.nan), any_.index, any_.columns)


def day_ic(pred: np.ndarray, y: np.ndarray, day: np.ndarray) -> float:
    d = pd.DataFrame({"p": pred, "y": y, "d": day})
    r = d.groupby("d")[["p", "y"]].rank()
    r["d"] = d["d"]
    return float(r.groupby("d")[["p", "y"]].corr().xs("p", level=1)["y"].mean())


def _ridge(xx, xy, lam):
    return np.linalg.solve(xx + lam * np.eye(len(xx)), xy)


def fit_ridge(x, y, day, tr, va):
    z = np.nan_to_num(x[tr])
    xx, xy = z.T @ z, z.T @ y[tr]
    v = np.nan_to_num(x[va])
    best = max(RIDGE, key=lambda a: day_ic(v @ _ridge(xx, xy, a), y[va], day[va]))
    z = np.nan_to_num(x)
    w = _ridge((z.T @ z).astype("float64"), (z.T @ y).astype("float64"), best)
    return (lambda q: np.nan_to_num(q) @ w), {"lambda": best}, np.abs(w)


def fit_lgb(x, y, day, tr, va):
    import lightgbm as lgb

    p = {**LGB, "seed": SEEDS[0]}
    ds = lgb.Dataset(x[tr], y[tr])
    m = lgb.train(p, ds, 1000, valid_sets=[lgb.Dataset(x[va], y[va], reference=ds)], callbacks=[lgb.early_stopping(50, verbose=False)])
    n, full = max(1, m.best_iteration), lgb.Dataset(x, y, free_raw_data=False)
    ms = [lgb.train({**LGB, "seed": s}, full, n) for s in SEEDS]
    return (lambda q: np.mean([m.predict(q, num_threads=6) for m in ms], axis=0)), {"rounds": n}, np.mean([m.feature_importance("gain") for m in ms], axis=0)


def rolling(p: uf.Panel, pool: pd.DataFrame, x: np.ndarray, ix: pd.MultiIndex, cols: list[str], groups: dict[str, list[int]], variants: dict, log=print) -> tuple[dict, list]:
    """x:按日期排好的行(股票池里的股票日)。→ ({做法: 日期 × 股票的预测}, 每年的训练说明)"""
    day = ix.get_level_values(0)
    dates, code = day.unique(), p.close.columns.get_indexer(ix.get_level_values(1))
    preds, info = {k: [] for k in variants}, []
    for year in range(FIRST, dates[-1].year + 1):
        cut = dates[dates < f"{year}-01-01"][-1]
        n = day.searchsorted(cut, side="right")
        f = uf.forward_returns(p.until(cut), H).where(pool)                       # 只给截到上一年末的行情:标签用不到预测年
        r = ((f.rank(axis=1, pct=True) - 0.5) * 3.46).reindex(index=dates).to_numpy("float32")
        y = r[dates.get_indexer(day[:n]), code[:n]]
        ok = np.flatnonzero(~np.isnan(y))
        y, d = y[ok], day[:n][ok]
        assert d.max() < cut
        v0 = dates[dates < f"{year}-01-01"][-252]
        tr, va = np.asarray(d <= dates[dates.get_loc(v0) - GAP]), np.asarray(d >= v0)
        i0, i1 = day.searchsorted(pd.Timestamp(f"{year}-01-01")), day.searchsorted(pd.Timestamp(f"{year}-12-31"), side="right")
        for k, (model, g) in variants.items():
            t, c = time.time(), groups[g]
            whole = len(c) == x.shape[1]
            xt = x[ok] if whole else x[np.ix_(ok, c)]
            pred, note, w = (fit_ridge if model == "ridge" else fit_lgb)(xt, y, d.to_numpy(), tr, va)
            preds[k].append(pd.Series(pred(x[i0:i1] if whole else x[i0:i1][:, c]).astype("float32"), index=ix[i0:i1]))
            top = [cols[c[j]] for j in np.argsort(-w)[:5]]
            info.append({"variant": k, "year": year, "rows": len(ok), "last_label_day": str(d.max())[:10], **note, "top": top, "secs": round(time.time() - t, 1)})
            log(json.dumps(info[-1], ensure_ascii=False), flush=True)
            del xt
    return {k: pd.concat(v).unstack(level=1).sort_index() for k, v in preds.items()}, info


def quintile(sig: pd.DataFrame, fwd: pd.DataFrame, dates, back: int = H // ad.STEP) -> pd.DataFrame:
    """预测最好的五分之一,相对股票池等权。换手和 20 个交易日前那次的名单比。"""
    s, f = sig.reindex(index=dates), fwd.reindex(index=dates)
    ok = s.notna() & f.notna()
    top = s.where(ok).rank(axis=1, pct=True) > 0.8
    gross = f.where(top).mean(axis=1) - f.where(ok).mean(axis=1)
    old = top.shift(back, fill_value=False)
    turn = 1 - (top & old).sum(axis=1) / top.sum(axis=1)
    turn.iloc[:back] = turn.iloc[back:].mean()
    return pd.DataFrame({"gross": gross, "turnover": turn, "net": gross - turn * ad.COST_BPS / 1e4})


def judge(sigs: dict[str, pd.DataFrame], fwd: pd.DataFrame, seg: dict, size: pd.DataFrame) -> dict:
    out = {}
    dates = seg["train"] + seg["valid"]
    ann = 252 / H * 100
    for k, s in sigs.items():
        s = s.reindex(index=dates)
        ic, q = daily_rank_ic(s, fwd), quintile(s, fwd, dates)
        res = de.residualize(s, {"成交额": size.reindex(index=dates)})
        ric = daily_rank_ic(res, fwd)
        r = {}
        for g in ("train", "valid"):
            x = q["net"].reindex(seg[g]).dropna()
            r[g] = {**fa._stat(ic, seg[g], ad.LAG), "net_ann_pct": round(float(x.mean()) * ann, 2), "net_t": round(de.nw_t(x.to_numpy(), ad.LAG), 2),
                    "gross_ann_pct": round(float(q["gross"].reindex(seg[g]).mean()) * ann, 2), "turnover": round(float(q["turnover"].reindex(seg[g]).mean()), 2),
                    "resid_ic": fa._stat(ric, seg[g], ad.LAG)}
        r["ic_by_year"] = {int(y): round(float(v.mean()), 4) for y, v in ic.groupby(ic.index.year)}
        tier = np.ceil(s.where(fwd.notna()).rank(axis=1, pct=True) * 5)
        ex = fwd.where(tier.notna()).sub(fwd.where(tier.notna()).mean(axis=1), axis=0)
        r["quintile_ann_pct"] = {g: [round(float(ex.reindex(seg[g]).where(tier.reindex(seg[g]) == i).mean(axis=1).mean()) * ann, 1) for i in range(1, 6)] for g in seg}
        out[k] = r
    q = fa.bh(pd.Series({k: 2 * norm.sf(abs(r["train"]["t"])) for k, r in out.items()}))
    for k, r in out.items():
        a, b = r["train"], r["valid"]
        r["q"] = float(q[k])
        rank_ok = a["ic"] > 0 and r["q"] < fa.Q_MAX and b["ic"] > 0 and b["t"] > fa.T_VALID
        money = a["net_ann_pct"] > 0 and b["net_ann_pct"] > 0 and a["net_t"] >= 2
        r["verdict"] = "收下" if rank_ok and money else "只会排序" if rank_ok else "不够"
    return out


def matrix(classic: dict[str, pd.DataFrame], feat: Path, pool: pd.DataFrame) -> tuple[np.ndarray, pd.MultiIndex, list[str], dict]:
    """→ (股票日 × 特征的排名矩阵 float32, 索引, 列名, 分组)。逐列填,不同时占两份内存。"""
    st = pool.stack()
    ix = st[st].index
    di, ci = pool.index.get_indexer(ix.get_level_values(0)), pool.columns.get_indexer(ix.get_level_values(1))
    files = sorted((feat / "feat").glob("part_*.parquet"))
    names = list(pd.read_parquet(files[0]).columns) if files else []
    cols = list(classic) + names
    x = np.empty((len(ix), len(cols)), "float32")
    for j, k in enumerate(classic):
        x[:, j] = classic[k].to_numpy()[di, ci]
    for s in range(0, len(names), 40):                                 # 一次读 40 列,换成当天排名
        some = names[s:s + 40]
        f = pd.concat([pd.read_parquet(p, columns=some) for p in files])
        a, b = pool.index.get_indexer(f.index.get_level_values(0)), pool.columns.get_indexer(f.index.get_level_values(1))
        for k in some:
            g = np.full(pool.shape, np.nan, "float32")
            g[a, b] = f[k].to_numpy()
            x[:, cols.index(k)] = pct(pd.DataFrame(g, pool.index, pool.columns), pool).to_numpy()[di, ci]
    n = len(classic)
    return x, ix, cols, {"classic": list(range(n)), "a158": list(range(n, len(cols))), "all": list(range(len(cols)))}


def main(argv=None) -> int:
    from services import arctic_store as st

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--uri", required=True)
    ap.add_argument("--sec", type=Path, required=True)
    ap.add_argument("--features", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    t0 = time.time()
    lib = st.get_library(st.LIB_US, uri=a.uri, create=False)
    p = uf.load("2015-01-01", SPEC["periods"]["valid"][1], lib)
    pool = uf.pool(p).loc["2016-01-01":]
    fund, _ = ad.fund_panels(p, lib, a.sec)
    raw = {**uf.compute(p), **fund}
    del raw["UF15"]                                                    # 和 UF01 是同一个量的行业内版本
    raw = {k: pct(v.reindex(index=pool.index).replace([np.inf, -np.inf], np.nan), pool) for k, v in raw.items()}
    sigs = {"大类等权": theme_score(raw)}
    x, ix, cols, groups = matrix(raw, a.features, pool)
    print(f"矩阵 {x.shape},{time.time() - t0:.0f} 秒", flush=True)
    pr, info = rolling(p, pool, x, ix, cols, groups, {k: v for k, v in VARIANTS.items() if v[0] != "theme"})
    sigs.update(pr)
    del x
    seg = ad.signal_days(p.close.index, SPEC)
    fwd = uf.forward_returns(p, H).reindex(index=pool.index).where(pool)
    res = judge(sigs, fwd, seg, uf.size_proxy(p).reindex(index=pool.index).where(pool))
    a.out.write_text(json.dumps({"spec": SPEC, "periods": {g: [str(d[0].date()), str(d[-1].date()), len(d)] for g, d in seg.items()}, "results": res, "folds": info},
                                ensure_ascii=False, indent=1, default=float) + "\n")
    pd.concat({k: v.loc[v.index >= f"{FIRST}-01-01"] for k, v in sigs.items()}, axis=1).astype("float32").to_parquet(a.out.with_suffix(".parquet"))
    for k, r in res.items():
        t, v = r["train"], r["valid"]
        print(f"{k:16s} {r['verdict']} q {r['q']:.3f} | IC {t['ic']:+.3f}(t{t['t']:.1f}) / {v['ic']:+.3f}(t{v['t']:.1f}) | 最好一档扣费 {t['net_ann_pct']:+.1f}%(t{t['net_t']:.1f}) / "
              f"{v['net_ann_pct']:+.1f}%(t{v['net_t']:.1f}) 换手 {t['turnover']:.2f} | 五档 {r['quintile_ann_pct']} | 逐年 {r['ic_by_year']}")
    print(f"{time.time() - t0:.0f} 秒")
    return 0


if __name__ == "__main__":
    sys.exit(main())
