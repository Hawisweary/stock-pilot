"""D13 因子拥挤度:每个因子"最该买的那 20% 股票"现在有多挤。

拥挤度是尾部风险提示,不是择时信号:它想回答"出事时会不会更惨",不预测涨跌。能不能做到见 scripts/crowding_study.py。

每周取一天(当周最后一个交易日),在统一股票池(research_clean)里按因子排序,取前 20%,算三样:
  估值 val    这批股票的市净率中位数 ÷ 全池中位数(取对数)。变贵 = 已经被买上去了
  换手 turn   近 20 日自由流通换手率中位数 ÷ 全池中位数(取对数)。变高 = 交易集中到这里
  同动 comove 近 60 日剔掉全池平均后的日收益,两两相关系数的平均。变高 = 同一批资金在一起进出
每样都换成"在自己过去 5 年里排第几"(只用当时及以前的数据,不到 2 年不给),三样平均 ×100 = 拥挤度。
因子之间不能横着比绝对值,只能比各自的历史分位。没做的:持仓重叠(基金持仓季度才有)、质量类因子(要按公告日的财务面板)。

只读 ArcticDB,不写库。结果存 data/cache/factor_crowding.json,周度任务刷新,接口只读这个文件。
"""
from __future__ import annotations

import json
import os
from typing import Optional

import numpy as np
import pandas as pd

import config
from services import arctic_store as st
from services import research_clean as rc

CACHE_PATH = os.path.join(config.DATA_DIR, "cache", "factor_crowding.json")
START = "2016-01-01"
FRAC, TURN_DAYS, CORR_DAYS, MIN_CORR_DAYS = 0.2, 20, 60, 40
WINDOW, MIN_WEEKS = 250, 100                    # 周:约 5 年 / 2 年
HIGH, LOW = 70, 30
PARTS = {"val": "估值", "turn": "换手", "comove": "同涨同跌"}

FACTORS = {                                     # 都是"越大越该买"
    "mom20": ("短期动量", "近 20 日涨得最多的"),
    "mom250": ("长期动量", "过去一年涨得最多的，不算最近一个月"),
    "rev20": ("反转", "近 20 日跌得最多的"),
    "lowvol": ("低波动", "近 20 日波动最小的"),
    "lowturn": ("低换手", "近 20 日换手最低的"),
    "bp": ("低市净率", "市净率最低的"),
    "ep": ("低市盈率", "市盈率最低的，亏损的不算"),
    "div": ("高股息", "股息率最高的"),
    "small": ("小市值", "市值最小的"),
}
# 策略主要靠哪个因子选股。综合评分类策略靠很多项,不硬套
STRATEGY_FACTOR = {"momentum": "mom20", "reversal": "rev20", "low_volatility": "lowvol", "dividend_defensive": "div"}


def week_ends(dates: pd.DatetimeIndex) -> pd.DatetimeIndex:
    """每个自然周的最后一个交易日;最后一周不满也取到最新一天。"""
    s = pd.Series(dates, index=dates)
    return pd.DatetimeIndex(s.groupby(dates.to_period("W-SUN")).last().to_numpy())


def basic_ready_day(pb: pd.Series, min_rows: int = 1000) -> pd.Timestamp:
    """估值(daily_basic)已经齐了的最近一天;pb 索引是 (日期, 代码)。"""
    n = pb.dropna().groupby(level=0).size()
    return n[n >= min_rows].index.max()


def factor_values(close: pd.DataFrame, ret: pd.DataFrame, turn20: pd.DataFrame, basic: dict, at: pd.DatetimeIndex) -> dict:
    c = close.ffill()
    m20 = (c / c.shift(20) - 1).loc[at]
    pos = lambda x: x.where(x > 0)  # noqa: E731
    return {
        "mom20": m20, "mom250": (c.shift(20) / c.shift(250) - 1).loc[at], "rev20": -m20,
        "lowvol": -ret.rolling(20, min_periods=15).std().loc[at], "lowturn": -turn20.loc[at],
        "bp": 1 / pos(basic["pb"]), "ep": 1 / pos(basic["pe_ttm"]), "div": pos(basic["dv_ttm"]),
        "small": -np.log(pos(basic["total_mv"])),
    }


def mean_pair_corr(x: np.ndarray) -> float:
    """天 × 股票 → 两两相关系数的平均。用"标准化后求和的方差"直接算,不用真的配对。"""
    x = x[:, np.isfinite(x).sum(axis=0) >= MIN_CORR_DAYS]
    x = np.where(np.isfinite(x), x, 0.0)
    x = x - x.mean(axis=0)
    sd = x.std(axis=0)
    z = x[:, sd > 1e-9] / sd[sd > 1e-9]
    n = z.shape[1]
    return float(((z.sum(axis=1) ** 2).mean() - n) / (n * (n - 1))) if n >= 20 else float("nan")


def top_group(row: np.ndarray, pool: np.ndarray) -> np.ndarray:
    """池内因子值最大的 20%(bool)。有值的不足 100 只就不选。"""
    ok = pool & np.isfinite(row)
    out = np.zeros(len(row), bool)
    n = int(ok.sum())
    if n >= 100:
        i = np.flatnonzero(ok)
        out[i[np.argsort(-row[i], kind="stable")[: int(n * FRAC)]]] = True
    return out


def measure(values: dict, pool: pd.DataFrame, ret: pd.DataFrame, turn20: pd.DataFrame, pb: pd.DataFrame) -> tuple[dict, dict]:
    """→ ({因子: 日期 × [val, turn, comove]}, {因子: 日期 × 代码 的前 20% bool})。"""
    at, r = pool.index, ret.to_numpy()
    where = ret.index.get_indexer(at)
    P, T, B = pool.to_numpy(), turn20.loc[at].to_numpy(), pb.where(pb > 0).to_numpy()
    rows = {f: np.full((len(at), 3), np.nan) for f in values}
    tops = {f: np.zeros(P.shape, bool) for f in values}
    V = {f: v.to_numpy() for f, v in values.items()}
    for i, k in enumerate(where):
        if P[i].sum() < 500 or k + 1 < CORR_DAYS:
            continue
        w = r[k + 1 - CORR_DAYS: k + 1]
        ex = w - np.nanmean(w[:, P[i]], axis=1, keepdims=True)
        pb_all, turn_all = np.nanmedian(B[i, P[i]]), np.nanmedian(T[i, P[i]])
        for f in values:
            g = top_group(V[f][i], P[i])
            if not g.any():
                continue
            tops[f][i] = g
            rows[f][i] = np.log(np.nanmedian(B[i, g]) / pb_all), np.log(np.nanmedian(T[i, g]) / turn_all), mean_pair_corr(ex[:, g])
    cols = list(PARTS)
    return ({f: pd.DataFrame(a, index=at, columns=cols) for f, a in rows.items()},
            {f: pd.DataFrame(a, index=at, columns=pool.columns) for f, a in tops.items()})


def score(parts: pd.DataFrame) -> pd.DataFrame:
    """三项各自的历史分位(0–100)+ score。只看当时及以前,当天自己算在内。"""
    p = parts.rolling(WINDOW, min_periods=MIN_WEEKS).rank(pct=True) * 100
    p["score"] = p[list(PARTS)].mean(axis=1, skipna=False)
    return p


def _wide(symbol: str, col: str, lo, hi, lib, adjust: bool = False) -> pd.DataFrame:
    """按年分段读,省内存。adjust:后复权收盘价(后复权不依赖截止日,分段读也一致)。"""
    a, b = pd.Timestamp(lo), pd.Timestamp(hi) if hi else pd.Timestamp.now()
    out = []
    for y in range(a.year, b.year + 1):
        s, e = max(a, pd.Timestamp(y, 1, 1)), min(b, pd.Timestamp(y, 12, 31))
        d = st.read_daily(s, e, columns=[col], adjust="hfq", lib=lib) if adjust else st.read_panel(symbol, s, e, columns=[col], lib=lib)
        if len(d):
            out.append(d[col].unstack("ts_code").astype("float32"))
    return pd.concat(out).sort_index()


def load(start: str = START, end: Optional[str] = None, lib=None, staging: Optional[str] = None) -> dict:
    lib = lib or st.get_library(st.LIB_CN, create=False)
    lo = pd.Timestamp(start) - pd.Timedelta(days=400)
    ctx = rc.load_context(start, end, lib=lib, staging=staging)
    pool = ctx.pool.mask
    ready = basic_ready_day(st.read_panel(st.BASIC, pool.index[-1] - pd.Timedelta(days=40), end, columns=["pb"], lib=lib)["pb"])
    pool = pool.loc[:ready]                      # 当天的估值要到第二天的每日任务才补上,最后一周只取到估值齐了的那天
    at, cols = week_ends(pool.index), pool.columns
    pool = pool.loc[at]
    source = ctx.source
    del ctx
    close = _wide(st.DAILY, "close", lo, end, lib, adjust=True).reindex(columns=cols)
    ret = close.ffill().pct_change(fill_method=None).where(close.notna())
    turn = _wide(st.BASIC, "turnover_rate_f", lo, end, lib).reindex(index=close.index, columns=cols)
    turn20 = turn.rolling(TURN_DAYS, min_periods=10).mean()
    del turn
    basic = {c: _wide(st.BASIC, c, start, end, lib).reindex(index=at, columns=cols) for c in ("pb", "pe_ttm", "dv_ttm", "total_mv")}
    return {"pool": pool, "close": close, "ret": ret, "turn20": turn20, "basic": basic, "source": source}


def compute(start: str = START, end: Optional[str] = None, lib=None, staging: Optional[str] = None) -> tuple[dict, dict, dict]:
    """→ (三项原值, 前 20% 名单, 取到的数据)。"""
    d = load(start, end, lib, staging)
    v = factor_values(d["close"], d["ret"], d["turn20"], d["basic"], d["pool"].index)
    parts, tops = measure(v, d["pool"], d["ret"], d["turn20"], d["basic"]["pb"])
    return parts, tops, d


def level(s: Optional[float]) -> Optional[str]:
    return None if s is None else "拥挤" if s >= HIGH else "冷清" if s <= LOW else "正常"


def _r(x, nd: int = 1) -> Optional[float]:
    return round(float(x), nd) if x is not None and np.isfinite(x) else None


def payload(parts: dict, source: dict) -> dict:
    out = []
    for f, raw in parts.items():
        s = score(raw)
        last, has = s.iloc[-1], s["score"].dropna()
        now = _r(last["score"], 0)
        name, desc = FACTORS[f]
        prev = s["score"].iloc[-5] if len(s) > 5 else np.nan
        out.append({
            "id": f, "name": name, "desc": desc, "score": now, "level": level(now), "month_ago": _r(prev, 0),
            "parts": {k: {"pct": _r(last[k], 0), "ratio": _r(np.exp(raw[k].iloc[-1]) if k != "comove" else raw[k].iloc[-1], 3)} for k in PARTS},
            "history": [{"date": d.strftime("%Y-%m-%d"), "score": _r(v, 0)} for d, v in has.items()],
        })
    out.sort(key=lambda x: -(x["score"] if x["score"] is not None else -1))
    n = len(next(iter(parts.values())))
    return {"as_of": next(iter(parts.values())).index[-1].strftime("%Y-%m-%d"), "weeks": n, "high": HIGH, "low": LOW,
            "part_names": PARTS, "strategy_factor": STRATEGY_FACTOR, "source": source, "factors": out}


def refresh(lib=None, staging: Optional[str] = None, path: Optional[str] = None) -> dict:
    parts, _, d = compute(lib=lib, staging=staging)
    out = payload(parts, d["source"])
    path = path or CACHE_PATH
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    os.replace(tmp, path)
    return out


def get_crowding() -> dict:
    try:
        with open(CACHE_PATH, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {"pending": True, "factors": []}


def for_strategy(strategy: Optional[str]) -> Optional[dict]:
    """策略主要靠的那个因子现在多挤;综合评分类策略或还没算过返回 None。"""
    fid = STRATEGY_FACTOR.get(strategy or "")
    d = get_crowding() if fid else {}
    f = next((x for x in d.get("factors", []) if x["id"] == fid), None)
    return {"factor": f["name"], "score": f["score"], "level": f["level"], "as_of": d["as_of"]} if f and f["score"] is not None else None
