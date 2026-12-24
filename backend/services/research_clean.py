"""研究数据清洗流水线(重构清单 P5;决策表第 7 条)。因子计算、体检、回测、ML 都用这一套规则,不要各写各的。

所有面板都是 交易日 × ts_code。只用当天及以前能知道的数据:
  股票池   当天有行情且有复权因子(没有的是北交所股票的新三板时期、换代码后留下的旧代码重复数据)、不是 ST / 退市整理(按当时的名称)、上市满 1 年、近 20 日日均成交额不在后 20%;含退市股
  去极值   每天截面 中位数 ± k × 1.4826 × MAD;MAD 为 0(一大半股票同一个值)时退回 1% / 99% 分位
  标准化   每天截面 z 分数或百分位排名
  中性化   每天对 行业哑变量 + ln(总市值) 做最小二乘取残差;行业、市值都用当天的
  缺失     不填补:没有因子值 / 没有市值的当天为空;财务值按公告日向前沿用,超过 max_age_days 作废

用法:
    ctx = load_context("2020-01-01", "2025-06-30")
    out = clean(raw, ctx.pool, ctx.industry, ctx.log_mv)      # out.values / out.report
"""
from __future__ import annotations

import warnings
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import NamedTuple, Optional

import numpy as np
import pandas as pd

UNKNOWN_IND = "未知"


@dataclass(frozen=True)
class PoolRules:
    """改了默认值就升 version,结果里会带上。"""
    version: str = "2026-12-24"
    min_listed_days: int = 244        # 交易日
    drop_st: bool = True
    drop_amount_frac: float = 0.2
    amount_window: int = 20


class Pool(NamedTuple):
    mask: pd.DataFrame                # bool
    dropped: pd.DataFrame             # 交易日 × 原因:每天每条规则剔掉几只(按顺序,一只只记第一条)
    rules: dict


class Context(NamedTuple):
    pool: Pool
    industry: pd.DataFrame            # 当时的申万一级行业名;没有为 NaN
    log_mv: pd.DataFrame              # ln(总市值)
    source: dict                      # 名称、行业各取自哪里


class Cleaned(NamedTuple):
    values: pd.DataFrame
    report: dict


# ── 股票池 ──

def interval_mask(tab: pd.DataFrame, dates: pd.DatetimeIndex, codes, start: str = "start_date", end: str = "end_date") -> pd.DataFrame:
    """区间表(ts_code + 起止日,含两端,空 = 不限)→ 交易日 × 代码 bool。"""
    out = np.zeros((len(dates), len(codes)), bool)
    pos = {c: i for i, c in enumerate(codes)}
    for code, a, b in zip(tab["ts_code"], tab[start], tab[end]):
        if code in pos:
            i = 0 if pd.isna(a) else dates.searchsorted(a)
            j = len(dates) if pd.isna(b) else dates.searchsorted(b, side="right")
            out[i:j, pos[code]] = True
    return pd.DataFrame(out, index=dates, columns=list(codes))


def st_mask(names: pd.DataFrame, dates: pd.DatetimeIndex, codes) -> pd.DataFrame:
    """当天叫 ST / *ST,或名称带"退"(退市整理期)。"""
    bad = names[names["is_st"].astype(bool) | names["name"].fillna("").str.contains("退")]
    return interval_mask(bad, dates, codes)


def stock_pool(close: pd.DataFrame, amount: pd.DataFrame, st: Optional[pd.DataFrame], rules: PoolRules = PoolRules(),
               listed: Optional[pd.DataFrame] = None) -> Pool:
    """close:停牌日为空。面板要从 min_listed_days 以前开始;面板第一天就在的当作早已上市。
    listed:bool,当天是否已上市(停牌也算,用复权因子有没有值判断);不给就按有没有行情 —— 开头正好长期停牌的老股票会被当成新股。"""
    if rules.drop_st and st is None:
        raise ValueError("要剔 ST 却没有历史名称数据;确实不剔就传 PoolRules(drop_st=False)")
    has = close.notna()
    first = (has if listed is None else listed.reindex(index=has.index, columns=has.columns, fill_value=False)).to_numpy().argmax(axis=0)
    age = np.arange(len(has))[:, None] - first[None, :]
    young = pd.DataFrame((age < rules.min_listed_days) & (first[None, :] != 0), index=has.index, columns=has.columns)
    bad_st = st.reindex(index=has.index, columns=has.columns, fill_value=False) if rules.drop_st else has & False
    left = has & ~young & ~bad_st
    amt = amount.fillna(0).rolling(rules.amount_window, min_periods=rules.amount_window).mean().where(left)
    mask = left & (amt.rank(axis=1, pct=True) > rules.drop_amount_frac)
    dropped = pd.DataFrame({"上市不满": (has & young).sum(axis=1), "ST / 退市整理": (has & ~young & bad_st).sum(axis=1),
                            "成交额太小": (left & ~mask).sum(axis=1), "留下": mask.sum(axis=1)})
    return Pool(mask, dropped, asdict(rules))


def industry_panel(members: pd.DataFrame, dates: pd.DatetimeIndex, codes, src: str = "SW2021", level: str = "l1_name") -> pd.DataFrame:
    """申万成员区间表 → 交易日 × 代码 的行业名。换行业当天算新行业(和 cn_reference.sw_industry 一致)。"""
    m = members[members["src"] == src].sort_values("in_date", na_position="first", kind="stable")
    names = sorted(m[level].dropna().unique())
    num = {n: i for i, n in enumerate(names)}
    out = np.full((len(dates), len(codes)), -1, np.int16)
    pos = {c: i for i, c in enumerate(codes)}
    for code, a, b, n in zip(m["ts_code"], m["in_date"], m["out_date"], m[level]):
        if code in pos and n in num:
            i = 0 if pd.isna(a) else dates.searchsorted(a)
            j = len(dates) if pd.isna(b) else dates.searchsorted(b, side="right")
            out[i:j, pos[code]] = num[n]
    lut = np.array([*names, None], dtype=object)            # -1 落到最后一个
    return pd.DataFrame(lut[out], index=dates, columns=list(codes))


def asof_panel(rows: pd.DataFrame, dates: pd.DatetimeIndex, codes, value: str, known: str = "known_date",
               period: str = "end_date", max_age_days: int = 400) -> pd.DataFrame:
    """财务值按公告日对齐:每天取已公告的最新报告期(同一期取最新更正),报告期超过 max_age_days 的作废。"""
    out = np.full((len(dates), len(codes)), np.nan)
    pos = {c: i for i, c in enumerate(codes)}
    d = rows.dropna(subset=[known, period]).sort_values(["ts_code", known, period], kind="stable")
    for code, g in d.groupby("ts_code", sort=False):
        if code not in pos:
            continue
        best = pd.Timestamp.min
        at = dates.searchsorted(g[known].to_numpy())
        for i, per, v in zip(at, g[period], g[value]):
            if per < best:                                  # 晚公告的旧报告期更正,不能盖掉新一期
                continue
            best = per
            j = dates.searchsorted(per + pd.Timedelta(days=max_age_days), side="right")
            out[i:, pos[code]] = np.nan
            out[i:max(i, j), pos[code]] = v
    return pd.DataFrame(out, index=dates, columns=list(codes))


# ── 截面处理(每一行 = 一天,互不影响)──

def clip_mad(x: pd.DataFrame, k: float = 5.0) -> pd.DataFrame:
    v = x.to_numpy(float)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)      # 整天没有值的行
        med = np.nanmedian(v, axis=1, keepdims=True)
        mad = 1.4826 * np.nanmedian(np.abs(v - med), axis=1, keepdims=True)
        lo, hi = med - k * mad, med + k * mad
        flat = ~(mad[:, 0] > 0)
        if flat.any():
            lo[flat], hi[flat] = (np.nanquantile(v[flat], q, axis=1, keepdims=True) for q in (0.01, 0.99))
        return pd.DataFrame(np.clip(v, lo, hi), index=x.index, columns=x.columns)


def zscore(x: pd.DataFrame) -> pd.DataFrame:
    sd = x.std(axis=1, ddof=0)
    return x.sub(x.mean(axis=1), axis=0).div(sd.where(sd > 1e-12), axis=0)


def rank01(x: pd.DataFrame) -> pd.DataFrame:
    return x.rank(axis=1, pct=True)


def neutral_row(y: np.ndarray, group: np.ndarray, size: np.ndarray) -> np.ndarray:
    """y 对 行业哑变量 + size 回归的残差。先在行业内各自减均值、再做一元回归,和带哑变量的最小二乘完全等价。
    y 或 size 为空的位置返回空;少于 30 只返回全空(以前少于 8 只时原样返回没中性化的值)。"""
    out = np.full(len(y), np.nan)
    ok = np.isfinite(y) & np.isfinite(size)
    if ok.sum() < 30:
        return out
    _, g = np.unique(group[ok], return_inverse=True)
    n = np.bincount(g)
    yy, ss = (a[ok] - (np.bincount(g, a[ok]) / n)[g] for a in (y, size))
    den = ss @ ss
    out[ok] = yy - (ss @ yy) / den * ss if den > 1e-12 else yy
    return out


def neutralize(x: pd.DataFrame, industry: pd.DataFrame, log_mv: pd.DataFrame) -> pd.DataFrame:
    """没有行业的股票单独算一组。"""
    ind = industry.reindex(index=x.index, columns=x.columns)
    codes, _ = pd.factorize(ind.to_numpy().ravel())
    g = codes.reshape(ind.shape)
    s = log_mv.reindex(index=x.index, columns=x.columns).to_numpy(float)
    v = x.to_numpy(float)
    return pd.DataFrame(np.vstack([neutral_row(v[i], g[i], s[i]) for i in range(len(v))]) if len(v) else v,
                        index=x.index, columns=x.columns)


def clean(raw: pd.DataFrame, pool: Pool, industry: Optional[pd.DataFrame] = None, log_mv: Optional[pd.DataFrame] = None,
          *, mad_k: float = 5.0, scale: str = "z") -> Cleaned:
    """股票池 → 去极值 → 标准化 → (给了行业和市值才)中性化 → 再标准化。"""
    if scale not in ("z", "rank"):
        raise ValueError("scale 只能是 z 或 rank")
    if (industry is None) != (log_mv is None):
        raise ValueError("中性化要同时给行业和市值")
    norm = zscore if scale == "z" else rank01
    x = raw.replace([np.inf, -np.inf], np.nan)
    m = pool.mask.reindex(index=x.index, columns=x.columns, fill_value=False)
    x = x.where(m)
    n0 = int(x.notna().to_numpy().sum())
    c = clip_mad(x, mad_k)
    rep = {"rules": pool.rules, "days": len(x), "pool_per_day": _mean(m.sum(axis=1)), "with_value_per_day": _mean(x.notna().sum(axis=1)),
           "coverage": round(n0 / max(1, int(m.to_numpy().sum())), 4),
           "clipped": round(float((c != x).where(x.notna(), False).to_numpy().sum()) / max(1, n0), 4), "neutral": industry is not None}
    y = norm(c)
    if industry is not None:
        y = neutralize(y, industry, log_mv)
        rep["lost_no_size"] = round(1 - int(y.notna().to_numpy().sum()) / max(1, n0), 4)
        y = norm(y)
    return Cleaned(y, rep)


# ── 取数(只读)──

def load_context(start: str, end: Optional[str] = None, lib=None, rules: PoolRules = PoolRules(), staging: Optional[str] = None) -> Context:
    """从 ArcticDB 取行情、总市值、历史名称、历史行业。往前多读 min_listed_days 天,新股才判断得准。"""
    from services import arctic_store as st
    from services import cn_reference as ref

    lib = lib or st.get_library(st.LIB_CN, create=False)
    lead = (pd.Timestamp(start) - pd.Timedelta(days=int(rules.min_listed_days * 1.6) + 30)).strftime("%Y-%m-%d")
    daily = st.read_panel(st.DAILY, lead, end, lib=lib, columns=["close", "amount"])
    close, amount = (daily[c].unstack("ts_code").sort_index().astype("float32") for c in ("close", "amount"))
    dates, codes = close.index, close.columns
    adj = st.read_panel(st.ADJ, lead, end, lib=lib)["adj_factor"].unstack("ts_code").reindex(index=dates, columns=codes).notna()
    close = close.where(adj)
    listed = adj.copy()
    late = [c for c in codes if not adj[c].iloc[0]]          # 面板开头没有因子:是新股,还是正好在长期停牌?往前查一次
    if late:
        seen = st.read_panel(st.ADJ, None, lead, codes=late, lib=lib).index.get_level_values(1).unique()
        listed[[c for c in seen if c in listed.columns]] = True
    names, src_n = ref.load_names(lib, staging)
    st_days = st_mask(names, dates, codes) if len(names) else None
    pool = stock_pool(close, amount, st_days, rules, listed=listed)
    keep = dates >= pd.Timestamp(start)
    pool = Pool(pool.mask.loc[keep], pool.dropped.loc[keep], pool.rules)
    mem, src_i = load_members(lib, staging)
    if mem.empty:
        raise FileNotFoundError("没有申万历史行业(ArcticDB sw_member 或 staging/sw)")
    mv = st.read_panel(st.BASIC, start, end, lib=lib, columns=["total_mv"])["total_mv"].unstack("ts_code")
    mv = mv.reindex(index=dates[keep], columns=codes)
    return Context(pool, industry_panel(mem, dates[keep], codes), np.log(mv.where(mv > 0)), {"names": src_n, "industry": src_i})


def load_members(lib=None, staging: Optional[str] = None) -> tuple[pd.DataFrame, str]:
    """申万成员区间表:ArcticDB 有就用,没有用 staging 原始文件(开发机)。"""
    from config import DATA_DIR
    from services import cn_reference as ref

    t = ref._table(ref.SW_MEMBER, lib)
    if not t.empty:
        return t, "arctic"
    root = Path(staging) if staging else Path(DATA_DIR) / "staging" / "tushare"
    _, member, _ = ref.load_staging_sw(root)
    return member, ("staging" if len(member) else "none")


def _mean(s: pd.Series) -> float:
    return round(float(s.mean()), 1) if len(s) else 0.0
