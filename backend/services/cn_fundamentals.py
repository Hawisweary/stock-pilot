"""A 股三大报表 + 财务指标(P1 第 5 条)的 ArcticDB 存储格式与时点(point-in-time)查询。

数据来自 Tushare income_vip / balancesheet_vip / cashflow_vip / fina_indicator_vip 全字段,
按报告期下载的原始文件见 scripts/stage3_download.py,导入见 scripts/arctic_import_fin.py。

布局(库 cn_market,每类报表一个 symbol):
- symbol:fin_income / fin_balancesheet / fin_cashflow / fin_indicator
- 索引 (known_date, ts_code):known_date = 这一行数据"最早能被知道的日期",见 known_date 规则;
  新公告的数据总是落在索引末尾,以后每日同步可以直接追加
- 列:end_date(报告期)、ann_date、f_ann_date(日期型)、report_type / comp_type / end_type /
  update_flag(代码,字符串)、known_src(known_date 取自哪里),其余数值列一律 float64,原字段名不改
- 一行 = 一个版本。同一 (ts_code, end_date) 的首次披露、更正、调整后报表都保留,不覆盖

known_date 规则(防未来函数,宁晚勿早):
- 取 ann_date 和 f_ann_date 中较晚的一个(Tushare:ann_date 公告日期,f_ann_date 实际公告日期;
  更正后的版本 f_ann_date 是更正公告日)
- 两个都缺:用法定披露截止日(一季报 4/30、半年报 8/31、三季报 10/31、年报次年 4/30),known_src='deadline'
- 公告日早于报告期末(源数据错误):同样用法定披露截止日,known_src='deadline_fix'
- fina_indicator 没有 f_ann_date:update_flag=1 的行借用同一报告期利润表(report_type 1)最晚的
  known_date(晚于自身 ann_date 时),known_src='income';否则更正后的指标会在原公告日就"被知道"

版本键:(ts_code, end_date, report_type, ann_date, f_ann_date, update_flag)。完全相同的行去重;
版本键相同但数值不同的,后读到的覆盖前面的(导入时计数,报告里列出)。

时点查询规则(pit_fundamentals):
- 只看 known_date ≤ as_of(含当日)的行
- 默认只用 report_type 1(合并报表)和 4(调整合并报表,即下一年报告里重述的上年数):
  两者都是"合并口径的某个版本";单季(2/3)、母公司(6–10)、调整前(5/11/12)口径不同,不混用
- 每只股票先取最新报告期,同一报告期再取最新版本:按 known_date、update_flag、ann_date、
  f_ann_date、report_type 依次排序取最后一行
"""
from __future__ import annotations

from typing import Iterable, Optional

import numpy as np
import pandas as pd

from services import arctic_store as st

STATEMENTS = {
    "income": "fin_income",
    "balancesheet": "fin_balancesheet",
    "cashflow": "fin_cashflow",
    "fina_indicator": "fin_indicator",
}
INDEX = ["known_date", "ts_code"]
DATE_COLS = ("end_date", "ann_date", "f_ann_date")
CODE_COLS = ("report_type", "comp_type", "end_type", "update_flag")
META_COLS = ("end_date", "ann_date", "f_ann_date", "report_type", "comp_type", "end_type", "update_flag", "known_src")
VERSION_KEY = ("ts_code", "end_date", "report_type", "ann_date", "f_ann_date", "update_flag")
DEFAULT_REPORT_TYPES = ("1", "4")
_SORT = ("end_date", "known_date", "update_flag", "ann_date", "f_ann_date", "report_type")


def symbol_for(statement: str) -> str:
    try:
        return STATEMENTS[statement]
    except KeyError:
        raise ValueError(f"未知报表 {statement!r},可选 {list(STATEMENTS)}") from None


# ── Tushare 原始数据 → 存储格式 ──────────────────────────────────────


def _to_date(s: pd.Series) -> pd.Series:
    """'20240420' / 20240420 / 20240420.0 / None → datetime64(无效为 NaT)。"""
    txt = s.map(lambda v: None if v is None or (isinstance(v, float) and np.isnan(v)) else str(v).split(".")[0][:8])
    return pd.to_datetime(txt, format="%Y%m%d", errors="coerce")


def _to_code(s: pd.Series) -> pd.Series:
    """代码列统一成字符串:1 / 1.0 / '1' → '1',空值 → None。"""
    def one(v):
        if v is None or (isinstance(v, float) and np.isnan(v)) or v is pd.NA:
            return None
        if isinstance(v, (int, np.integer)) or (isinstance(v, (float, np.floating)) and float(v).is_integer()):
            return str(int(v))
        return str(v).strip() or None
    return s.map(one).astype(object)


def statutory_deadline(end_date: pd.Series) -> pd.Series:
    """法定披露截止日;不是季末的报告期用 +120 天。"""
    y, m = end_date.dt.year, end_date.dt.month
    out = end_date + pd.Timedelta(days=120)
    for mm, (dy, md) in {3: (0, "0430"), 6: (0, "0831"), 9: (0, "1031"), 12: (1, "0430")}.items():
        hit = m == mm
        if hit.any():
            out[hit] = pd.to_datetime((y[hit] + dy).astype(int).astype(str) + md, format="%Y%m%d")
    return out


def from_tushare_fin(raw: pd.DataFrame, statement: str) -> tuple[pd.DataFrame, dict]:
    """Tushare 报表原始行 → 索引 (known_date, ts_code) 的存储格式。返回 (数据, 统计)。"""
    symbol_for(statement)
    info = {"raw_rows": len(raw), "exact_dups": 0, "no_end_date": 0, "key_conflicts": 0,
            "kept_as_str": [], "known_src": {}}
    if raw.empty:
        return pd.DataFrame(index=pd.MultiIndex.from_arrays([[], []], names=INDEX)), info
    df = raw.copy()
    df["ts_code"] = df["ts_code"].astype(str).str.strip().str.upper()
    for c in DATE_COLS:
        if c in df.columns:
            df[c] = _to_date(df[c])
    for c in CODE_COLS:
        if c in df.columns:
            df[c] = _to_code(df[c])
    fixed = {"ts_code", *DATE_COLS, *CODE_COLS}
    for c in df.columns:
        if c in fixed:
            continue
        num = pd.to_numeric(df[c], errors="coerce")
        lost = df[c].notna() & num.isna()
        if lost.any() and df[c].dtype == object:
            # 不是数字的字段不硬转(会丢值),原样存字符串,并在统计里列出
            df[c] = df[c].map(lambda v: None if v is None or (isinstance(v, float) and np.isnan(v)) else str(v))
            info["kept_as_str"].append(c)
        else:
            df[c] = num.astype("float64")
    before = len(df)
    df = df.drop_duplicates()
    info["exact_dups"] = before - len(df)
    miss = df["end_date"].isna()
    info["no_end_date"] = int(miss.sum())
    df = df[~miss].copy()

    ann = df["ann_date"] if "ann_date" in df.columns else pd.Series(pd.NaT, index=df.index)
    fann = df["f_ann_date"] if "f_ann_date" in df.columns else pd.Series(pd.NaT, index=df.index)
    known = pd.concat([ann, fann], axis=1).max(axis=1)
    src = pd.Series("ann_date", index=df.index, dtype=object)
    src[fann.notna() & (ann.isna() | (fann > ann))] = "f_ann_date"
    none = known.isna()
    if none.any():
        known[none] = statutory_deadline(df.loc[none, "end_date"])
        src[none] = "deadline"
    # 公告日早于报告期末是源数据错误(实测 603400.SH 2026 中报指标 ann_date=20260422),按缺失处理
    early = known < df["end_date"]
    info["known_before_end"] = int(early.sum())
    if early.any():
        known[early] = statutory_deadline(df.loc[early, "end_date"])
        src[early] = "deadline_fix"
    df["known_date"] = known.astype("datetime64[ns]")
    df["known_src"] = src

    key = [c for c in VERSION_KEY if c in df.columns]
    dup = df.duplicated(key, keep="last")
    info["key_conflicts"] = int(dup.sum())
    df = df[~dup]
    info["known_src"] = df["known_src"].value_counts().to_dict()
    out = df.set_index(INDEX).sort_index(kind="mergesort")
    return out, info


def apply_correction_dates(fina: pd.DataFrame, income: Optional[pd.DataFrame]) -> tuple[pd.DataFrame, int]:
    """fina_indicator 没有 f_ann_date:update_flag=1 的行借用同报告期利润表最晚的 known_date(更晚时)。"""
    if fina.empty or income is None or income.empty or "update_flag" not in fina.columns:
        return fina, 0
    inc = income.reset_index()
    if "report_type" in inc.columns:
        inc = inc[inc["report_type"].isin(["1"])]
    latest = inc.groupby(["ts_code", "end_date"])["known_date"].max().rename("_inc_known")
    f = fina.reset_index().join(latest, on=["ts_code", "end_date"])
    hit = (f["update_flag"] == "1") & f["_inc_known"].notna() & (f["_inc_known"] > f["known_date"])
    f.loc[hit, "known_date"] = f.loc[hit, "_inc_known"]
    f.loc[hit, "known_src"] = "income"
    f = f.drop(columns="_inc_known").set_index(INDEX).sort_index(kind="mergesort")
    return f, int(hit.sum())


def merge_versions(existing: Optional[pd.DataFrame], new: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    """库里已有版本 + 新读到的版本:按版本键合并,新读到的覆盖同键旧值;库里有、新文件里没有的版本保留。"""
    if existing is None or existing.empty:
        return new, {"kept_old": 0, "new_versions": len(new), "changed": 0, "unchanged": 0}
    a, b = existing.reset_index(), new.reset_index()
    key = [c for c in VERSION_KEY if c in a.columns or c in b.columns]
    for c in key:
        for d in (a, b):
            if c not in d.columns:
                d[c] = None
    cols = sorted(set(a.columns) | set(b.columns))
    a, b = a.reindex(columns=cols), b.reindex(columns=cols)
    vals = [c for c in cols if c not in key and c not in ("known_date", "known_src")]
    for c in vals:  # 两边类型对齐,数值比较才不受读回类型影响
        if a[c].dtype == object or b[c].dtype == object:
            a[c], b[c] = a[c].astype(object), b[c].astype(object)

    def key_hash(d) -> np.ndarray:
        # 版本键 → 每行一个 64 位哈希;日期转整数(NaT 为固定值),代码空值统一成 "",库里读回的 None / NaN 与新数据一致
        parts = {}
        for c in key:
            s = d[c]
            if pd.api.types.is_datetime64_any_dtype(s):
                parts[c] = s.astype("int64")
            else:
                parts[c] = s.astype(object).where(s.notna(), "").astype(str)
        return pd.util.hash_pandas_object(pd.DataFrame(parts), index=False).to_numpy()

    ka, kb = key_hash(a), key_hash(b)
    va = pd.Series(pd.util.hash_pandas_object(a[vals], index=False).to_numpy(), index=ka)
    vb = pd.Series(pd.util.hash_pandas_object(b[vals], index=False).to_numpy(), index=kb)
    va, vb = va[~va.index.duplicated(keep="last")], vb[~vb.index.duplicated(keep="last")]
    both = va.index.intersection(vb.index)
    changed = int((va.reindex(both) != vb.reindex(both)).sum())
    merged = pd.concat([a, b], ignore_index=True)
    merged = merged[~pd.Series(np.concatenate([ka, kb])).duplicated(keep="last").to_numpy()]
    stats = {"kept_old": int(len(va.index.difference(vb.index))), "new_versions": int(len(vb.index.difference(va.index))),
             "changed": changed, "unchanged": int(len(both) - changed)}
    return merged.set_index(INDEX).sort_index(kind="mergesort"), stats


# ── 读 ────────────────────────────────────────────────────────────────


def _columns(lib, symbol: str, snapshot=None) -> list[str]:
    return [c.name for c in lib.get_description(symbol, as_of=snapshot).columns]


def _empty() -> pd.DataFrame:
    return pd.DataFrame(index=pd.Index([], name="ts_code"))


def pit_fundamentals(as_of, codes: Optional[Iterable[str]] = None, fields: Optional[list[str]] = None,
                     statement: str = "income", report_types: Optional[Iterable[str]] = DEFAULT_REPORT_TYPES,
                     period=None, lookback_days: Optional[int] = None, lib=None, snapshot=None) -> pd.DataFrame:
    """截至 as_of(含当日)已公告的数据:每只股票最新报告期的最新版本,索引 ts_code。

    - codes:6 位代码或 ts_code;None = 全市场
    - fields:要的数值列(Tushare 原字段名);None = 全部。元数据列(end_date、known_date 等)总会带上
    - report_types:默认合并报表 1 + 调整合并报表 4;None = 不过滤。fina_indicator 没有此列,不过滤
    - period:只看某一报告期(如 '20231231'),返回该期截至 as_of 的最新版本
    - lookback_days:只看 as_of 前 N 天内公告的行(读得更快;更早公告、之后再没公告的股票会被漏掉)
    - snapshot:ArcticDB 快照名(复现用)
    """
    symbol = symbol_for(statement)
    lib = lib or st.get_library()
    if not lib.has_symbol(symbol, as_of=snapshot):
        return _empty()
    have = set(_columns(lib, symbol, snapshot))
    if fields is not None:
        unknown = [f for f in fields if f not in have]
        if unknown:
            raise KeyError(f"{symbol} 没有字段 {unknown}")
    end = pd.Timestamp(as_of).normalize()
    start = end - pd.Timedelta(days=lookback_days) if lookback_days else None
    cols = None if fields is None else list(dict.fromkeys([c for c in META_COLS if c in have] + list(fields)))

    from arcticdb import QueryBuilder

    qb = None
    conds = []
    if codes is not None:
        conds.append(("ts_code", st.to_ts_codes(codes)))
    if report_types is not None and "report_type" in have:
        conds.append(("report_type", [str(r) for r in report_types]))
    for col, vals in conds:
        qb = qb or QueryBuilder()
        qb = qb[qb[col].isin(vals)]
    if period is not None:
        qb = qb or QueryBuilder()
        qb = qb[qb["end_date"] == pd.Timestamp(str(period))]
    df = lib.read(symbol, date_range=(start, end), columns=cols, query_builder=qb, as_of=snapshot).data
    if df.empty:
        return _empty()
    df = df.copy().reset_index()  # copy:ArcticDB 读出的宽表是分块的,直接 reset_index 会报 PerformanceWarning
    order = ["ts_code"] + [c for c in _SORT if c in df.columns]
    df = df.sort_values(order, na_position="first", kind="mergesort")
    return df.groupby("ts_code", sort=True).tail(1).set_index("ts_code").sort_index()


def history(code: str, statement: str = "income", fields: Optional[list[str]] = None,
            lib=None, snapshot=None) -> pd.DataFrame:
    """一只股票的全部版本(所有报告期、所有 report_type),按报告期、known_date 排序。"""
    symbol = symbol_for(statement)
    lib = lib or st.get_library()
    if not lib.has_symbol(symbol, as_of=snapshot):
        return pd.DataFrame()
    have = _columns(lib, symbol, snapshot)
    cols = None if fields is None else list(dict.fromkeys([c for c in META_COLS if c in have] + list(fields)))
    from arcticdb import QueryBuilder

    qb = QueryBuilder()
    qb = qb[qb["ts_code"] == st.to_ts_codes([code])[0]]
    df = lib.read(symbol, columns=cols, query_builder=qb, as_of=snapshot).data.copy().reset_index()
    order = [c for c in _SORT if c in df.columns]
    return df.sort_values(order, na_position="first", kind="mergesort").reset_index(drop=True)
