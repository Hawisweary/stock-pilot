"""D14 多因子风险模型(A 股,日频)。

每天用统一股票池(research_clean)做一次截面回归:
    个股当天收益 = 大盘 + 所在行业(申万一级) + Σ 风格暴露 × 风格收益 + 个股自己的
- 暴露全部用**前一天收盘**时已知的数据
- 风格暴露先去极值,再减市值加权平均、除以标准差;行业收益按市值加权合计为 0。所以"大盘" = 全市场市值加权的涨跌
- 回归按 √总市值 加权(小票噪声大)
- 回归只用股票池,算出来的收益套到全部股票上;缺历史的新股风格按平均(0)算

风格:市值、便宜(市净率 + 市盈率)、股息、一年动量(不算最近一个月)、近 20 日涨幅、波动(60 日)、换手(60 日)。
没有成长、质量(要按公告日的财务面板,以后再加)。

风险 = 因子协方差(指数加权,半衰期 90 天,Newey-West 2 阶)+ 个股特质方差(半衰期 60 天,向同市值档的平均收 30%)。

结果存 data/cache/risk_model/:factors.parquet(日期 × 因子收益)、stocks.parquet(日期、代码、行业、暴露、特质收益)、
latest.parquet(最新收盘的暴露 + 特质方差)、meta.json。
只读 ArcticDB,不写库。每日任务刷新(scripts/risk_model.py)。
"""
from __future__ import annotations

import json
import os
import shutil
from typing import Optional

import numpy as np
import pandas as pd

import config
from services import arctic_store as st
from services import research_clean as rc
from services.study_inputs import wide_by_year

DIR = os.path.join(config.DATA_DIR, "cache", "risk_model")
START = "2025-06-01"                       # 模拟组合最早从 2026-06 开始,协方差要往前 250 天
STYLES = {"size": "大市值", "value": "便宜", "div": "高股息", "mom": "一年涨得多", "rise20": "近 20 日涨得多", "vol": "波动大", "turn": "换手高"}
MKT, UNKNOWN = "大盘", rc.UNKNOWN_IND
COV_DAYS, COV_HL, SPEC_HL, SPEC_MIN, SHRINK, NW_LAG = 250, 90, 60, 40, 0.3, 2


# ── 暴露 ──

def raw_styles(close: pd.DataFrame, ret: pd.DataFrame, turn: pd.DataFrame, basic: dict) -> dict:
    """日期 × 代码;第 t 行只用到 t 日收盘。value 分两项,标准化之后再合。"""
    c = close.ffill()
    pos = lambda x: x.where(x > 0)  # noqa: E731
    return {
        "size": np.log(pos(basic["total_mv"])), "bp": 1 / pos(basic["pb"]), "ep": 1 / pos(basic["pe_ttm"]),
        "div": basic["dv_ttm"].fillna(0).where(basic["total_mv"].notna()),
        "mom": c.shift(20) / c.shift(250) - 1, "rise20": c / c.shift(20) - 1,
        "vol": ret.rolling(60, min_periods=40).std(), "turn": np.log(pos(turn.rolling(60, min_periods=40).mean())),
    }


def standardize(x: np.ndarray, pool: np.ndarray, cap: np.ndarray) -> np.ndarray:
    """一天的一个风格。用池内的中位数 / 分位去极值,市值加权均值为 0,池内标准差为 1;缺的填 0。"""
    ok = pool & np.isfinite(x) & np.isfinite(cap)
    if ok.sum() < 100:
        return np.zeros(len(x))
    med = np.median(x[ok])
    mad = 1.4826 * np.median(np.abs(x[ok] - med))
    lo, hi = (med - 3 * mad, med + 3 * mad) if mad > 0 else np.quantile(x[ok], [0.01, 0.99])
    y = np.clip(x, lo, hi)
    sd = y[ok].std()
    if not sd > 1e-12:
        return np.zeros(len(x))
    return np.nan_to_num((y - np.average(y[ok], weights=cap[ok])) / sd)


def regress(r: np.ndarray, ind: np.ndarray, n_ind: int, S: np.ndarray, cap: np.ndarray) -> tuple[float, np.ndarray, np.ndarray, float]:
    """一天的加权截面回归 → (大盘, 各行业, 各风格, R²)。行业收益市值加权合计为 0(没有股票的行业记 0)。"""
    w = np.sqrt(cap)
    c = np.bincount(ind, cap, n_ind)
    live = np.flatnonzero(c > 0)
    D = np.zeros((len(r), n_ind))
    D[np.arange(len(r)), ind] = 1.0
    last = live[-1]
    J = D[:, live[:-1]] - D[:, [last]] * (c[live[:-1]] / c[last])
    X = np.column_stack([np.ones(len(r)), J, S])
    b, *_ = np.linalg.lstsq(X * w[:, None], r * w, rcond=None)
    f_ind = np.zeros(n_ind)
    k = len(live) - 1
    f_ind[live[:-1]] = b[1:1 + k]
    f_ind[last] = -(c[live[:-1]] @ b[1:1 + k]) / c[last]
    e = r - X @ b
    m = np.average(r, weights=w ** 2)
    return float(b[0]), f_ind, b[1 + k:], float(1 - (w ** 2 @ e ** 2) / (w ** 2 @ (r - m) ** 2))


# ── 估计 ──

def estimate(start: str = START, end: Optional[str] = None, lib=None, staging: Optional[str] = None) -> dict:
    """→ {factors: 日期 × (大盘、行业、风格), stocks: 长表, latest: 最新一天收盘的暴露, r2: 日期 → R², industries, source, pool: 股票池}。"""
    lib = lib or st.get_library(st.LIB_CN, create=False)
    begin = (pd.Timestamp(start) - pd.Timedelta(days=15)).strftime("%Y-%m-%d")      # 第一天要用前一天的暴露
    ctx = rc.load_context(begin, end, lib=lib, staging=staging)
    pool, industry, source = ctx.pool.mask, ctx.industry, ctx.source
    del ctx
    lo = pd.Timestamp(begin) - pd.Timedelta(days=400)
    cols = pool.columns
    close = wide_by_year(st.DAILY, "close", lo, end, lib, adjust=True).reindex(columns=cols)
    ret = close.ffill().pct_change(fill_method=None).where(close.notna())
    turn = wide_by_year(st.BASIC, "turnover_rate_f", lo, end, lib).reindex(index=close.index, columns=cols)
    days = pool.index
    basic = {c: wide_by_year(st.BASIC, c, begin, end, lib).reindex(index=close.index, columns=cols).ffill(limit=3)
             for c in ("total_mv", "pb", "pe_ttm", "dv_ttm")}               # 当天的每日指标晚上才出,先用前一天的
    raw = {k: v.loc[days].to_numpy(float) for k, v in raw_styles(close, ret, turn, basic).items()}
    cap = basic["total_mv"].loc[days].to_numpy(float)
    R, P, has = ret.loc[days].to_numpy(float), pool.to_numpy(), close.loc[days].notna().to_numpy()
    del close, ret, turn, basic
    names = sorted(pd.unique(industry.to_numpy().ravel()[pd.notna(industry.to_numpy().ravel())])) + [UNKNOWN]
    code = {n: i for i, n in enumerate(names)}
    ind = industry.fillna(UNKNOWN).apply(lambda s: s.map(code)).to_numpy(int)
    keys, rows, stocks, r2 = list(STYLES), [], [], {}

    def exposure_on(p: int) -> np.ndarray:
        z = {k: standardize(raw[k][p], P[p], cap[p]) for k in raw}
        z["value"] = standardize(z["bp"] + z["ep"], P[p], cap[p])
        return np.column_stack([z[k] for k in keys])

    for t in range(1, len(days)):
        p = t - 1
        if days[t] < pd.Timestamp(start):
            continue
        use = P[p] & np.isfinite(cap[p]) & np.isfinite(R[t])
        if use.sum() < 500:
            continue
        S = exposure_on(p)
        m, fi, fs, q = regress(R[t][use], ind[p][use], len(names), S[use], cap[p][use])
        rows.append(np.concatenate([[m], fi, fs]))
        r2[days[t]] = q
        ok = np.flatnonzero(has[p] | np.isfinite(R[t]))
        fit = m + fi[ind[p]] + S @ fs
        stocks.append(pd.DataFrame({"date": days[t], "code": cols[ok].str[:6], "industry": np.array(names)[ind[p][ok]],
                                    **{k: S[ok, i].astype("float32") for i, k in enumerate(keys)},
                                    "ret": R[t][ok].astype("float32"), "spec": (R[t] - fit)[ok].astype("float32"),
                                    "cap": cap[p][ok].astype("float32")}))
    idx, ok = pd.DatetimeIndex(list(r2)), np.flatnonzero(has[-1])
    latest = pd.DataFrame({"code": cols[ok].str[:6], "industry": np.array(names)[ind[-1][ok]], "cap": cap[-1][ok],
                           **{k: v[ok] for k, v in zip(keys, exposure_on(-1).T)}}).set_index("code")
    return {"factors": pd.DataFrame(rows, index=idx, columns=[MKT, *names, *keys]), "stocks": pd.concat(stocks, ignore_index=True),
            "r2": pd.Series(r2), "latest": latest, "industries": names, "source": source, "pool": pool}


# ── 风险 ──

def ewma_cov(f: pd.DataFrame, days: int = COV_DAYS, hl: float = COV_HL, lag: int = NW_LAG) -> pd.DataFrame:
    """因子日收益的协方差(日)。Newey-West 补上相邻几天的相关,再把负特征值截成 0。"""
    x = f.tail(days).to_numpy(float)
    w = 0.5 ** (np.arange(len(x))[::-1] / hl)
    w /= w.sum()
    x = x - w @ x
    v = (x * w[:, None]).T @ x
    for k in range(1, lag + 1):
        g = (x[k:] * w[k:, None]).T @ x[:-k]
        v += (1 - k / (lag + 1)) * (g + g.T)
    val, vec = np.linalg.eigh((v + v.T) / 2)
    return pd.DataFrame((vec * np.clip(val, 0, None)) @ vec.T, index=f.columns, columns=f.columns)


def specific_var(spec: pd.DataFrame, cap: pd.Series, hl: float = SPEC_HL) -> pd.Series:
    """日期 × 代码 的特质收益 → 每只的特质方差(日)。历史不够的用同市值档的平均。"""
    w = pd.Series(0.5 ** (np.arange(len(spec))[::-1] / hl), index=spec.index)
    n = spec.notna().sum()
    v = (spec ** 2).mul(w, axis=0).sum() / spec.notna().mul(w, axis=0).sum()
    v = v.where(n >= SPEC_MIN)
    b = pd.qcut(cap.reindex(v.index).rank(method="first"), 5, labels=False) if cap.notna().sum() >= 50 else pd.Series(0, index=v.index)
    g = v.groupby(b).transform("mean").fillna(v.mean())
    return (v * (1 - SHRINK) + g * SHRINK).fillna(g)


def exposures(rows: pd.DataFrame, factors: list) -> pd.DataFrame:
    """stocks 长表里一天的几行(索引 = 代码)→ 代码 × 因子 的暴露矩阵。"""
    a = np.zeros((len(rows), len(factors)))
    a[:, factors.index(MKT)] = 1.0
    a[np.arange(len(rows)), [factors.index(i) for i in rows["industry"]]] = 1.0
    a[:, [factors.index(k) for k in STYLES]] = rows[list(STYLES)].to_numpy(float)
    return pd.DataFrame(a, index=rows.index, columns=factors)


def group_of(factor: str) -> str:
    return "market" if factor == MKT else "style" if factor in STYLES else "industry"


def decompose_risk(w: pd.Series, X: pd.DataFrame, F: pd.DataFrame, spec: pd.Series) -> dict:
    """w:占总资产的比例(现金不算)。→ 年化波动 + 各部分占总方差的比例(加起来 100%)。"""
    x = w @ X
    fx = x * (F @ x)
    s = float((w ** 2 * spec.reindex(w.index)).sum())
    total = float(fx.sum()) + s
    g = fx.groupby(group_of).sum()
    return {"vol_ann_pct": round(float(np.sqrt(total * 244) * 100), 2),
            "share_pct": {k: round(float(g.get(k, 0) / total * 100), 1) for k in ("market", "style", "industry")} | {"specific": round(s / total * 100, 1)}}


# ── 存取 ──

def refresh(lib=None, staging: Optional[str] = None, path: Optional[str] = None) -> dict:
    path = path or DIR
    m = estimate(lib=lib, staging=staging)
    tmp = path + ".tmp"
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp)
    m["factors"].to_parquet(os.path.join(tmp, "factors.parquet"))
    m["stocks"].sort_values(["code", "date"]).to_parquet(os.path.join(tmp, "stocks.parquet"), index=False, row_group_size=100_000)
    spec = m["stocks"][m["stocks"]["date"].isin(m["factors"].index[-COV_DAYS:])].pivot(index="date", columns="code", values="spec")
    latest = m["latest"].assign(spec_var=specific_var(spec.reindex(columns=m["latest"].index), m["latest"]["cap"]))
    latest.to_parquet(os.path.join(tmp, "latest.parquet"))
    meta = {"start": str(m["factors"].index[0].date()), "end": str(m["factors"].index[-1].date()), "days": len(m["factors"]),
            "r2_mean": round(float(m["r2"].mean()), 3), "rows": len(m["stocks"]), "source": m["source"]}
    with open(os.path.join(tmp, "meta.json"), "w", encoding="utf-8") as fh:
        json.dump(meta, fh, ensure_ascii=False)
    os.makedirs(path, exist_ok=True)
    for n in ("factors.parquet", "stocks.parquet", "latest.parquet", "meta.json"):              # meta 最后换:读的人先看它
        os.replace(os.path.join(tmp, n), os.path.join(path, n))
    os.rmdir(tmp)
    return meta


def load_model(codes: Optional[list] = None, path: Optional[str] = None) -> Optional[dict]:
    """→ {factors, stocks(这些股票的长表), latest, meta};还没算过返回 None。"""
    path = path or DIR
    try:
        with open(os.path.join(path, "meta.json"), encoding="utf-8") as fh:
            meta = json.load(fh)
        f = pd.read_parquet(os.path.join(path, "factors.parquet"))
        s = pd.read_parquet(os.path.join(path, "stocks.parquet"), filters=[("code", "in", list(codes))] if codes is not None else None)
        latest = pd.read_parquet(os.path.join(path, "latest.parquet"))
    except (OSError, ValueError):
        return None
    return {"factors": f, "stocks": s, "latest": latest, "meta": meta}
