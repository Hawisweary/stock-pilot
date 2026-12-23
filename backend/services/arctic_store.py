"""ArcticDB 时序存储(D7 数据访问层)。

布局(2026-12-02 实测选定,见 docs/重构清单.md D7):
- 每类数据一个 symbol,全市场一张表,索引 (trade_date, ts_code),每个交易日整体追加一次。
  5000 只 × 2900 天:追加一天 0.02s、单日截面 0.01s、单股全历史 0.07s;
  "每只股票一个 symbol" 追加一天要 80s,不用。
- 一天是写入的最小单位:重写某天 = 整天替换(update),不做单条随机更新。
- 存原始值,复权在读取时算(SQLite 的 adj_close 是写入当时的前复权价,之后除权就过期)。
- 同一 symbol 同一时间只允许一个进程写(文件锁);读不受限,写入中读到的是完整的旧版本或新版本。
- 例行写入不保留旧版本(prune);需要复现时打快照(snapshot)。
- 逐日追加会产生碎片(500 天后单股读取 0.05s → 0.31s),定期 compact(defragment())。

symbol 约定(库 us_market,见 scripts/arctic_import_us.py):
- daily:open/high/low/close/volume/dividend/split —— 原始成交价(yfinance 的拆股调整已还原)、原始股数、
  每股现金分红(除息日)、拆股比例(1 = 无)
- adj_factor:后复权因子(由分红、拆股算出),用法与 A 股相同
- universe / instruments:标普 500 成分区间、每只股票的数据来源和覆盖情况(普通表)

symbol 约定(库 cn_market):
- daily:open/high/low/close/pre_close/change/change_pct/volume(股)/amount(元)
  —— 与 SQLite stock_daily_quotes 同名同单位(Tushare vol 手 ×100、amount 千元 ×1000)
- adj_factor:adj_factor(Tushare 原值;停牌日也有)
- daily_basic:Tushare daily_basic 原字段名和单位(去掉与 daily 重复的 close)
- sw_classify / sw_member / index_weight / namechange:申万行业、行业成员区间、指数月度成分权重、
  名称区间(含 ST)—— 写入和查询见 services/cn_reference.py、scripts/arctic_import_ref.py(P9 / P10)
"""
from __future__ import annotations

import contextlib
import fcntl
import os
import threading
from typing import Iterable, Optional
from urllib.parse import urlparse

import pandas as pd

import config

LIB_CN = "cn_market"
LIB_US = "us_market"  # 美股(D1):索引同样是 (trade_date, ts_code),ts_code 为 instrument 代码(如 AAPL、BRK.B)
DAILY, ADJ, BASIC = "daily", "adj_factor", "daily_basic"
INDEX = ["trade_date", "ts_code"]
PRICE_COLS = ("open", "high", "low", "close", "pre_close")

_lock = threading.Lock()
_instances: dict[tuple[int, str], object] = {}


def _adb():
    import arcticdb  # 延迟导入:没装 arcticdb 的环境(DATA_ENGINE=sqlite)不受影响

    return arcticdb


def get_arctic(uri: Optional[str] = None):
    """进程内单例。LMDB 规定同一进程只能打开一次同一路径;fork 后的子进程重新打开。"""
    uri = uri or config.ARCTIC_URI
    key = (os.getpid(), uri)
    with _lock:
        inst = _instances.get(key)
        if inst is None:
            p = urlparse(uri)
            if p.scheme == "lmdb":
                os.makedirs(p.path, exist_ok=True)
            inst = _adb().Arctic(uri)
            _instances[key] = inst
        return inst


def get_library(name: str = LIB_CN, uri: Optional[str] = None, create: bool = True):
    ac = get_arctic(uri)
    if not create:
        return ac.get_library(name)
    from arcticdb import LibraryOptions

    # dynamic_schema:Tushare 以后加字段可直接追加,旧行为空值
    return ac.get_library(name, create_if_missing=True, library_options=LibraryOptions(dynamic_schema=True))


@contextlib.contextmanager
def writer_lock(symbol: str, lib: str = LIB_CN, uri: Optional[str] = None, blocking: bool = True):
    """跨进程单写者锁(每个 lib.symbol 一把)。非 LMDB(如测试用 mem://)只做进程内互斥。"""
    uri = uri or config.ARCTIC_URI
    p = urlparse(uri)
    if p.scheme != "lmdb":
        with _lock:
            yield
        return
    lock_dir = os.path.join(p.path, ".locks")
    os.makedirs(lock_dir, exist_ok=True)
    fd = os.open(os.path.join(lock_dir, f"{lib}.{symbol}.lock"), os.O_CREAT | os.O_RDWR, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
        yield
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


# ── Tushare 原始数据 → 存储格式 ──────────────────────────────────────


def _indexed(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df["trade_date"] = pd.to_datetime(df["trade_date"].astype(str), format="%Y%m%d")
    df = df.drop_duplicates(INDEX, keep="last").set_index(INDEX).sort_index()
    return df


def from_tushare_daily(df: pd.DataFrame) -> pd.DataFrame:
    out = df.rename(columns={"pct_chg": "change_pct", "vol": "volume"})
    out["volume"] = out["volume"].astype("float64") * 100  # 手 → 股
    out["amount"] = out["amount"].astype("float64") * 1000  # 千元 → 元
    cols = ["ts_code", "trade_date", *PRICE_COLS, "change", "change_pct", "volume", "amount"]
    return _indexed(out[[c for c in cols if c in out.columns]]).astype("float64")


def from_tushare_adj(df: pd.DataFrame) -> pd.DataFrame:
    return _indexed(df[["ts_code", "trade_date", "adj_factor"]]).astype("float64")


def from_tushare_basic(df: pd.DataFrame) -> pd.DataFrame:
    return _indexed(df.drop(columns=["close"], errors="ignore")).astype("float64")


CONVERTERS = {DAILY: from_tushare_daily, ADJ: from_tushare_adj, BASIC: from_tushare_basic}


# ── 写 ────────────────────────────────────────────────────────────────


def last_date(symbol: str, lib=None) -> Optional[pd.Timestamp]:
    lib = lib or get_library()
    if not lib.has_symbol(symbol):
        return None
    t = lib.tail(symbol, 1).data
    return None if t.empty else t.index.get_level_values(0)[-1]


def write_days(symbol: str, df: pd.DataFrame, lib=None) -> dict:
    """按交易日写入:比已有末日新的追加,不新的整天替换。调用方须持有 writer_lock。"""
    lib = lib or get_library()
    if df.empty:
        return {"appended_days": 0, "replaced_days": 0}
    if list(df.index.names) != INDEX:
        raise ValueError(f"索引必须是 {INDEX}")
    df = df.sort_index()
    days = df.index.get_level_values(0)
    last = last_date(symbol, lib)
    if last is None:
        lib.write(symbol, df, prune_previous_versions=True)
        return {"appended_days": days.nunique(), "replaced_days": 0}
    old, new = df[days <= last], df[days > last]
    replaced = 0
    if not old.empty:
        # update 替换 [首日, 末日] 区间内的全部行:逐个连续区间写,避免误删中间未提供的日子
        for _, g in old.groupby(level=0, sort=True):
            lib.update(symbol, g, prune_previous_versions=True)
            replaced += 1
    if not new.empty:
        lib.append(symbol, new, prune_previous_versions=True)
    return {"appended_days": new.index.get_level_values(0).nunique(), "replaced_days": replaced}


def snapshot(name: str, lib=None) -> None:
    lib = lib or get_library()
    lib.snapshot(name)


def defragment(symbol: str, lib=None) -> bool:
    """合并逐日追加产生的小数据段(7.x:compact_data 取代 defragment_symbol_data)。"""
    lib = lib or get_library()
    if lib.has_symbol(symbol) and lib.compact_data_explain_plan(symbol).will_do_work:
        lib.compact_data(symbol, prune_previous_versions=True)
        return True
    return False


# ── 读 ────────────────────────────────────────────────────────────────


def _ts(d) -> Optional[pd.Timestamp]:
    return None if d is None else pd.Timestamp(d)


def _lib_codes(lib, codes: Iterable[str]) -> list[str]:
    if getattr(lib, "name", LIB_CN) == LIB_CN:
        return to_ts_codes(codes)
    return [str(c).strip().upper() for c in codes]


def to_ts_codes(codes: Iterable[str]) -> list[str]:
    """6 位代码 → ts_code。已带后缀的原样返回。"""
    out = []
    for c in codes:
        c = str(c).strip().upper()
        if "." in c:
            out.append(c)
        elif c.startswith(("6", "9")) and not c.startswith("92"):
            out.append(f"{c}.SH")
        elif c.startswith(("4", "8", "92")):
            out.append(f"{c}.BJ")
        else:
            out.append(f"{c}.SZ")
    return out


def read_panel(symbol: str, start=None, end=None, codes: Optional[Iterable[str]] = None,
               columns: Optional[list[str]] = None, lib=None, as_of: Optional[str] = None) -> pd.DataFrame:
    """读 (trade_date, ts_code) 面板。A 股 codes 可传 6 位代码或 ts_code,美股传 instrument 代码;as_of 为快照名。"""
    lib = lib or get_library()
    if not lib.has_symbol(symbol, as_of=as_of):
        return pd.DataFrame()
    qb = None
    if codes is not None:
        from arcticdb import QueryBuilder

        qb = QueryBuilder()
        qb = qb[qb["ts_code"].isin(_lib_codes(lib, codes))]
    dr = (_ts(start), _ts(end)) if (start or end) else None
    return lib.read(symbol, date_range=dr, columns=columns, query_builder=qb, as_of=as_of).data


def read_daily(start=None, end=None, codes: Optional[Iterable[str]] = None, columns: Optional[list[str]] = None,
               adjust: Optional[str] = None, lib=None, as_of: Optional[str] = None, with_ratio: bool = False) -> pd.DataFrame:
    """日线(原始价)。adjust='hfq' 后复权(价 × 因子);'qfq' 前复权(以区间内每只股票最后一个因子为基准)。
    with_ratio:多给一列 adj_ratio = 复权价 / 原始价(真实股数 = 复权股数 × adj_ratio)。"""
    lib = lib or get_library()
    df = read_panel(DAILY, start, end, codes, columns, lib, as_of)
    if adjust is None or df.empty:
        return df
    if adjust not in ("qfq", "hfq"):
        raise ValueError("adjust 只能是 None / 'qfq' / 'hfq'")
    adj = read_panel(ADJ, start, end, codes, None, lib, as_of)["adj_factor"]
    f = adj.reindex(df.index)
    if adjust == "qfq":
        base = adj.groupby(level="ts_code").last()
        f = f / base.reindex(df.index.get_level_values("ts_code")).to_numpy()
    df = df.copy()
    for c in PRICE_COLS:
        if c in df.columns:
            df[c] = df[c] * f
    if with_ratio:
        df["adj_ratio"] = f
    return df
