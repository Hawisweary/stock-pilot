"""A 股参考数据(P9 历史行业、P10 指数历史成分、历史 ST):Tushare 原始数据 → 存储格式 + 按日期查询。

存在 ArcticDB 库 cn_market(和日线同库),每类一个 symbol,每次导入整表重写(数据量小):

- sw_classify:申万行业分类表(普通表)。src(SW2014 / SW2021)、level(L1/L2/L3)、index_code、
  industry_code、industry_name、parent_code、is_pub —— Tushare index_classify 原字段
- sw_member:申万行业成员区间表(普通表)。ts_code、src、l1/l2/l3 的 code 和 name、in_date、out_date
  (NaT = 至今)、is_new、name(调入时的股票名)—— Tushare index_member_all 原字段,加 src
- index_weight:指数月度成分和权重。索引 (trade_date, ts_code),列 index_code、weight(%)。
  同一天同一只股票可能出现在几个指数里,所以索引不唯一,按 index_code 过滤后才唯一
- namechange:名称区间表(普通表)。ts_code、name、start_date、end_date(已按下一段名称的开始日截断;
  NaT = 至今)、raw_end_date(Tushare 原值)、ann_date、change_reason、is_st、st_type('ST' / '*ST' / '')、
  source('namechange' / 'inferred':原始文件里最早一条就是"撤销 ST"之类,推断之前是 ST,开始日未知)

区间边界约定(Tushare out_date / end_date 是否含当天还没用真实文件核对,见 docs/重构清单.md P9):
- 进入日当天算在内;调出日 / 结束日当天也算在内
- 同一只股票同一天落在两段里(调出日 = 新行业调入日)时,以调入日较晚的那段为准
所以无论 Tushare 的 out_date 是"最后一天"还是"调出生效日",换行业那天都取新行业。
"""
from __future__ import annotations

import re
import threading
from datetime import timedelta
from pathlib import Path
from typing import Iterable, Optional

import pandas as pd

from services import arctic_store as st

SW_CLASSIFY, SW_MEMBER, INDEX_WEIGHT, NAMECHANGE = "sw_classify", "sw_member", "index_weight", "namechange"
SYMBOLS = (SW_CLASSIFY, SW_MEMBER, INDEX_WEIGHT, NAMECHANGE)
SW_SRCS = ("SW2021", "SW2014")
LEVELS = ("l1", "l2", "l3")
# 指数 → 成分数(P10 验收:任意历史日期成分数与指数定义一致)
INDEX_SIZE = {"000300.SH": 300, "000905.SH": 500, "000906.SH": 800, "000852.SH": 1000}

CLASSIFY_COLS = ["src", "level", "index_code", "industry_code", "industry_name", "parent_code", "is_pub"]
MEMBER_COLS = ["ts_code", "src", "l1_code", "l1_name", "l2_code", "l2_name", "l3_code", "l3_name",
               "in_date", "out_date", "is_new", "name"]
NAME_COLS = ["ts_code", "name", "start_date", "end_date", "raw_end_date", "ann_date", "change_reason",
             "is_st", "st_type", "source"]

# ST、*ST、SST、S*ST(股改前带 S)开头的名称
ST_RE = re.compile(r"^S?(\*?)ST")


def st_type_of(name) -> str:
    """名称 → 'ST' / '*ST' / ''。"""
    m = ST_RE.match(str(name or "").strip().upper())
    if not m:
        return ""
    return "*ST" if m.group(1) else "ST"


def _dates(s: pd.Series) -> pd.Series:
    """Tushare 日期(YYYYMMDD 字符串 / 数字 / None)→ datetime64,空值 NaT。"""
    s = s.astype("string").str.strip().str[:8]
    s = s.where(s.str.fullmatch(r"\d{8}").fillna(False))
    return pd.to_datetime(s, format="%Y%m%d", errors="coerce").astype("datetime64[ns]")


def _str(s: pd.Series) -> pd.Series:
    """字符串列:空值统一 None(ArcticDB 存 object 列)。"""
    return s.astype(object).where(s.notna(), None).map(lambda v: None if v is None else str(v).strip())


def _day(day) -> pd.Timestamp:
    """'YYYYMMDD' / 'YYYY-MM-DD' / 20200131 / date / Timestamp → 当天 0 点。"""
    return pd.Timestamp(str(day) if isinstance(day, int) else day).normalize()


# ── Tushare 原始数据 → 存储格式 ──────────────────────────────────────


def from_tushare_classify(frames: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """{src: index_classify 结果} → sw_classify。文件里没有 src 列时用文件名里的 src。"""
    out = []
    for src, df in frames.items():
        d = df.copy()
        if "src" not in d.columns or d["src"].isna().all():
            d["src"] = src
        for c in CLASSIFY_COLS:
            if c not in d.columns:
                d[c] = None
        out.append(d[CLASSIFY_COLS])
    if not out:
        return pd.DataFrame(columns=CLASSIFY_COLS)
    d = pd.concat(out, ignore_index=True)
    for c in CLASSIFY_COLS:
        d[c] = _str(d[c])
    d["level"] = d["level"].str.upper()
    return d.drop_duplicates(["src", "index_code"], keep="last").sort_values(["src", "level", "index_code"]) \
        .reset_index(drop=True)


def _hierarchy(classify: pd.DataFrame, src: str) -> tuple[dict, dict]:
    """某套分类:index_code → level,index_code → 上级 index_code(由 parent_code = 上级 industry_code 换算)。"""
    c = classify[classify["src"] == src]
    level = dict(zip(c["index_code"], c["level"]))
    by_ind = dict(zip(c["industry_code"], c["index_code"]))
    parent = {ix: by_ind.get(p) for ix, p in zip(c["index_code"], c["parent_code"])}
    return level, parent


def infer_src(members: pd.DataFrame, classify: pd.DataFrame) -> tuple[pd.Series, dict]:
    """成员行属于哪套分类。index_member_all 文档说是 2021 版,但历史行(member_N)里可能有旧口径代码。

    某套分类里三个代码都在且层级、上下级对得上 → 属于这套;两套都对得上(代码没变的行业)→ SW2021;
    都对不上 → SW2021,计入 unknown。文件自带 src 列时直接用。
    """
    if "src" in members.columns and members["src"].notna().all():
        return members["src"].astype(str), {"from_file": len(members)}
    fits = {}
    for src in SW_SRCS:
        level, parent = _hierarchy(classify, src)
        l1, l2, l3 = members["l1_code"], members["l2_code"], members["l3_code"]
        ok = (l1.map(level).eq("L1") & l2.map(level).eq("L2") & l3.map(level).eq("L3")
              & l3.map(parent).eq(l2) & l2.map(parent).eq(l1))
        fits[src] = ok.fillna(False).to_numpy()
    a, b = fits["SW2021"], fits["SW2014"]
    src = pd.Series("SW2021", index=members.index)
    src[~a & b] = "SW2014"
    stats = {"SW2021_only": int((a & ~b).sum()), "SW2014_only": int((~a & b).sum()),
             "both_as_SW2021": int((a & b).sum()), "unknown_as_SW2021": int((~a & ~b).sum())}
    return src, stats


def from_tushare_member(frames: list[pd.DataFrame], classify: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    """index_member_all(is_new=Y / N)→ sw_member 区间表。"""
    frames = [f for f in frames if f is not None and not f.empty]
    if not frames:
        return pd.DataFrame(columns=MEMBER_COLS), {"rows": 0}
    d = pd.concat(frames, ignore_index=True)
    for c in MEMBER_COLS:
        if c not in d.columns:
            d[c] = None
    raw = len(d)
    for c in ("ts_code", "l1_code", "l1_name", "l2_code", "l2_name", "l3_code", "l3_name", "is_new", "name"):
        d[c] = _str(d[c])
    d["in_date"], d["out_date"] = _dates(d["in_date"]), _dates(d["out_date"])
    d["src"], src_stats = infer_src(d, classify)
    # Y、N 两个文件同一条记录出现两次:留有 out_date 的那条
    d = d.sort_values("out_date", na_position="first")
    key = ["ts_code", "src", "l1_code", "l2_code", "l3_code", "in_date"]
    d = d.drop_duplicates(key, keep="last")
    d = d.sort_values(["src", "ts_code", "in_date"], na_position="first").reset_index(drop=True)[MEMBER_COLS]
    bad_range = int((d["out_date"] < d["in_date"]).sum())
    # 同一只股票同一套分类内区间重叠(后一段调入日 ≤ 前一段调出日;调出日为空也算)
    nxt_in = d.groupby(["src", "ts_code"])["in_date"].shift(-1)
    overlap = int((nxt_in.notna() & (d["out_date"].isna() | (nxt_in <= d["out_date"]))).sum())
    same_day = int((nxt_in.notna() & (nxt_in == d["out_date"])).sum())
    stats = {"raw_rows": raw, "rows": len(d), "dup_dropped": raw - len(d), "src": src_stats,
             "stocks": {s: int(d.loc[d["src"] == s, "ts_code"].nunique()) for s in SW_SRCS},
             "out_before_in": bad_range, "overlap": overlap, "next_in_eq_out": same_day,
             "in_date_null": int(d["in_date"].isna().sum())}
    return d, stats


def from_tushare_index_weight(frames: dict[str, list[pd.DataFrame]]) -> pd.DataFrame:
    """{指数代码: [index_weight 每月结果]} → 索引 (trade_date, ts_code),列 index_code、weight。"""
    out = []
    for code, fs in frames.items():
        for f in fs:
            if f is None or f.empty:
                continue
            f = f.copy()
            if "index_code" not in f.columns or f["index_code"].isna().all():
                f["index_code"] = code
            out.append(f[["index_code", "con_code", "trade_date", "weight"]])
    if not out:
        idx = pd.MultiIndex.from_arrays([pd.DatetimeIndex([]), pd.Index([], dtype=object)], names=st.INDEX)
        return pd.DataFrame({"index_code": pd.Series([], dtype=object), "weight": pd.Series([], dtype="float64")},
                            index=idx)
    d = pd.concat(out, ignore_index=True).rename(columns={"con_code": "ts_code"})
    d["trade_date"] = _dates(d["trade_date"])
    d["index_code"], d["ts_code"] = _str(d["index_code"]), _str(d["ts_code"])
    d["weight"] = pd.to_numeric(d["weight"], errors="coerce").astype("float64")
    d = d.dropna(subset=["trade_date", "ts_code"])
    d = d.drop_duplicates(["index_code", "trade_date", "ts_code"], keep="last")
    d = d.sort_values(["trade_date", "index_code", "ts_code"])
    return d.set_index(st.INDEX)[["index_code", "weight"]]


def from_tushare_namechange(frames: list[pd.DataFrame]) -> tuple[pd.DataFrame, dict]:
    """namechange → 名称区间表(含 is_st)。

    - 同一 (ts_code, name, start_date) 重复的留一条(优先有 end_date 的)
    - 结束日 = min(Tushare end_date, 下一段开始日 − 1 天):区间不重叠,查询时任一日期最多落在一段里
    - 原始文件按公告日从 2015 年起下载,更早的名称没有;某只股票最早一条是"撤销 ST / 撤销*ST / 摘星"时,
      推断它之前是 ST,补一段开始日未知(NaT)的推断区间(source = 'inferred')
    """
    frames = [f for f in frames if f is not None and not f.empty]
    if not frames:
        return pd.DataFrame(columns=NAME_COLS), {"rows": 0}
    d = pd.concat(frames, ignore_index=True)
    for c in ("ts_code", "name", "start_date", "end_date", "ann_date", "change_reason"):
        if c not in d.columns:
            d[c] = None
    raw = len(d)
    d["ts_code"], d["name"], d["change_reason"] = _str(d["ts_code"]), _str(d["name"]), _str(d["change_reason"])
    for c in ("start_date", "end_date", "ann_date"):
        d[c] = _dates(d[c])
    d = d.dropna(subset=["ts_code"])
    d = d.sort_values("end_date", na_position="first")
    d = d.drop_duplicates(["ts_code", "name", "start_date"], keep="last")
    d = d.sort_values(["ts_code", "start_date", "ann_date"], na_position="first").reset_index(drop=True)
    d["raw_end_date"] = d["end_date"]
    nxt = d.groupby("ts_code")["start_date"].shift(-1)
    cut = nxt - timedelta(days=1)
    trunc = nxt.notna() & (d["end_date"].isna() | (d["end_date"] > cut))
    d.loc[trunc, "end_date"] = cut[trunc]
    d["st_type"] = d["name"].map(st_type_of)
    d["is_st"] = d["st_type"] != ""
    d["source"] = "namechange"
    # 推断:最早一条是摘帽 / 摘星
    first = d.groupby("ts_code", sort=False).head(1)
    reason = first["change_reason"].fillna("")
    removed = (reason.str.contains("撤销") & reason.str.upper().str.contains("ST")) | reason.str.contains("摘星")
    prior = first[removed & first["start_date"].notna()]
    inferred = pd.DataFrame({
        "ts_code": prior["ts_code"].to_numpy(), "name": None, "start_date": pd.NaT,
        "end_date": (prior["start_date"] - timedelta(days=1)).to_numpy(), "raw_end_date": pd.NaT, "ann_date": pd.NaT,
        "change_reason": None,
        "st_type": ["*ST" if ("*ST" in r.upper() or "摘星" in r) else "ST" for r in reason[prior.index]],
        "is_st": True, "source": "inferred",
    })
    if not inferred.empty:
        d = pd.concat([inferred, d], ignore_index=True)
    for c in ("start_date", "end_date", "raw_end_date", "ann_date"):
        d[c] = d[c].astype("datetime64[ns]")
    d["is_st"] = d["is_st"].astype(bool)
    d = d.sort_values(["ts_code", "start_date"], na_position="first").reset_index(drop=True)[NAME_COLS]
    stats = {"raw_rows": raw, "rows": len(d), "dup_dropped": raw - len(d) + len(inferred),
             "stocks": int(d["ts_code"].nunique()), "st_rows": int(d["is_st"].sum()),
             "st_stocks": int(d.loc[d["is_st"], "ts_code"].nunique()), "inferred": len(inferred),
             "end_truncated": int(trunc.sum()), "start_null": int((d["start_date"].isna() & (d["source"] == "namechange")).sum()),
             "change_reasons": d["change_reason"].value_counts().head(20).to_dict()}
    return d, stats


# ── 读原始文件(stage3_download.py 的目录布局)────────────────────────


def load_staging_sw(staging: Path) -> tuple[pd.DataFrame, pd.DataFrame, dict]:
    sw = Path(staging) / "sw"
    cls = {src: pd.read_parquet(p) for src in SW_SRCS if (p := sw / f"classify_{src}.parquet").exists()}
    classify = from_tushare_classify(cls)
    mem = [pd.read_parquet(p) for f in ("Y", "N") if (p := sw / f"member_{f}.parquet").exists()]
    member, stats = from_tushare_member(mem, classify)
    stats["classify_rows"] = {s: int((classify["src"] == s).sum()) for s in SW_SRCS}
    return classify, member, stats


def load_staging_index_weight(staging: Path, indexes: Optional[Iterable[str]] = None) -> pd.DataFrame:
    root = Path(staging) / "index_weight"
    codes = list(indexes) if indexes else sorted(p.name for p in root.glob("*") if p.is_dir()) if root.exists() else []
    frames = {c: [pd.read_parquet(p) for p in sorted((root / c).glob("*.parquet"))] for c in codes}
    return from_tushare_index_weight(frames)


def load_staging_namechange(staging: Path) -> tuple[pd.DataFrame, dict]:
    root = Path(staging) / "namechange"
    return from_tushare_namechange([pd.read_parquet(p) for p in sorted(root.glob("*.parquet"))] if root.exists() else [])


def load_names(lib=None, staging: Optional[str] = None) -> tuple[pd.DataFrame, str]:
    """历史名称区间表 → (表, 来源 arctic / staging / none)。ArcticDB 里没有时读下载目录的原始文件(开发机没导入这张表)。"""
    t = _table(NAMECHANGE, lib)
    if not t.empty:
        return t, "arctic"
    if staging:
        t, _ = load_staging_namechange(Path(staging))
        if not t.empty:
            return t, "staging"
    return pd.DataFrame(), "none"


# ── 读(只读查询)────────────────────────────────────────────────────

_cache_lock = threading.Lock()
_cache: dict[tuple, tuple] = {}


def _table(symbol: str, lib=None, as_of: Optional[str] = None) -> pd.DataFrame:
    """读整张小表(sw_member / namechange / sw_classify),按版本号缓存;重新导入后自动失效。"""
    lib = lib or st.get_library()
    if not lib.has_symbol(symbol, as_of=as_of):
        return pd.DataFrame()
    ver = lib.read_metadata(symbol, as_of=as_of).version
    key = (id(lib), symbol, as_of, ver)
    with _cache_lock:
        hit = _cache.get(key)
        if hit is not None:
            return hit[1]
    df = lib.read(symbol, as_of=as_of).data
    with _cache_lock:
        if len(_cache) > 32:
            _cache.clear()
        _cache[key] = (lib, df)  # 存 lib 引用,防止 id 被复用
    return df


def clear_cache() -> None:
    with _cache_lock:
        _cache.clear()


def _active(df: pd.DataFrame, start: str, end: str, day: pd.Timestamp) -> pd.Series:
    """区间 [start, end] 含两端;start 为空视为很早,end 为空视为至今。"""
    s, e = df[start], df[end]
    return (s.isna() | (s <= day)) & (e.isna() | (e >= day))


def _code(code: str) -> str:
    return st.to_ts_codes([code])[0]


def sw_industry_on(day, src: str = "SW2021", codes: Optional[Iterable[str]] = None, lib=None,
                   as_of: Optional[str] = None) -> pd.DataFrame:
    """某日全市场(或 codes)的申万行业。索引 ts_code,列 l1_code、l1_name … l3_name、in_date、out_date。

    当天落在两段里(换行业当天)取调入日较晚的一段。没有记录的股票不出现在结果里。
    """
    if src not in SW_SRCS:
        raise ValueError(f"src 只能是 {SW_SRCS}")
    m = _table(SW_MEMBER, lib, as_of)
    cols = [c for c in MEMBER_COLS if c not in ("ts_code", "src", "is_new", "name")]
    if m.empty:
        return pd.DataFrame(columns=cols, index=pd.Index([], name="ts_code"))
    d = _day(day)
    m = m[m["src"] == src]
    if codes is not None:
        m = m[m["ts_code"].isin(st.to_ts_codes(codes))]
    m = m[_active(m, "in_date", "out_date", d)]
    m = m.sort_values("in_date", na_position="first").drop_duplicates("ts_code", keep="last")
    return m.set_index("ts_code")[cols].sort_index()


def sw_industry(code: str, day, src: str = "SW2021", lib=None, as_of: Optional[str] = None) -> Optional[dict]:
    """某股票某日的申万行业:{l1_code, l1_name, l2_code, l2_name, l3_code, l3_name, in_date, out_date};没有返回 None。

    code 可传 6 位代码或 ts_code;src 默认 SW2021,可切 'SW2014'。
    """
    r = sw_industry_on(day, src, [code], lib, as_of)
    if r.empty:
        return None
    row = r.iloc[0].to_dict()
    return {k: (None if (v is pd.NaT or (isinstance(v, float) and pd.isna(v))) else v) for k, v in row.items()}


def index_dates(index_code: str, start=None, end=None, lib=None, as_of: Optional[str] = None) -> list[pd.Timestamp]:
    """某指数在库里有权重数据的日期(升序)。"""
    lib = lib or st.get_library()
    if not lib.has_symbol(INDEX_WEIGHT, as_of=as_of):
        return []
    from arcticdb import QueryBuilder

    qb = QueryBuilder()
    qb = qb[qb["index_code"] == index_code]
    dr = (st._ts(start), st._ts(end)) if (start or end) else None
    df = lib.read(INDEX_WEIGHT, date_range=dr, columns=["index_code"], query_builder=qb, as_of=as_of).data
    return sorted(df.index.get_level_values(0).unique())


def index_members(index_code: str, day, lib=None, as_of: Optional[str] = None) -> pd.DataFrame:
    """某日某指数的成分和权重:取 trade_date ≤ day 的最近一期。列 ts_code、weight、trade_date(所用那一期)。

    当天之前没有任何一期 → 空表。index_code 如 '000300.SH'。
    """
    lib = lib or st.get_library()
    empty = pd.DataFrame({"ts_code": pd.Series([], dtype=object), "weight": pd.Series([], dtype="float64"),
                          "trade_date": pd.Series([], dtype="datetime64[ns]")})
    if not lib.has_symbol(INDEX_WEIGHT, as_of=as_of):
        return empty
    from arcticdb import QueryBuilder

    d = _day(day)
    for start in (d - timedelta(days=100), None):  # 月度数据,一般近 100 天内就有;没有再往前全找
        qb = QueryBuilder()
        qb = qb[qb["index_code"] == index_code]
        df = lib.read(INDEX_WEIGHT, date_range=(start, d), query_builder=qb, as_of=as_of).data
        if not df.empty:
            break
    if df.empty:
        return empty
    last = df.index.get_level_values(0).max()
    out = df.xs(last, level=0)[["weight"]].reset_index()
    out["trade_date"] = last
    return out.sort_values("ts_code").reset_index(drop=True)


def name_on(code: str, day, lib=None, as_of: Optional[str] = None) -> Optional[str]:
    """某股票某日的名称(来自 namechange);推断区间名称未知,返回 None。"""
    t = _table(NAMECHANGE, lib, as_of)
    if t.empty:
        return None
    t = t[(t["ts_code"] == _code(code))]
    t = t[_active(t, "start_date", "end_date", _day(day))]
    return None if t.empty else t.iloc[-1]["name"]


def st_on(day, codes: Optional[Iterable[str]] = None, lib=None, as_of: Optional[str] = None) -> list[str]:
    """某日处于 ST / *ST 的股票(ts_code,升序)。"""
    t = _table(NAMECHANGE, lib, as_of)
    if t.empty:
        return []
    t = t[t["is_st"]]
    if codes is not None:
        t = t[t["ts_code"].isin(st.to_ts_codes(codes))]
    t = t[_active(t, "start_date", "end_date", _day(day))]
    return sorted(t["ts_code"].unique())


def is_st(code: str, day, lib=None, as_of: Optional[str] = None) -> bool:
    """某股票某日是否 ST / *ST。namechange 里没有这只股票的记录时返回 False(见模块说明:2015 年前的名称缺)。"""
    return bool(st_on(day, [code], lib, as_of))
