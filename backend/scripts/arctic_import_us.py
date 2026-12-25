"""阶段 2 · 美股(D1):阶段 3 下载的标普 500 成分 + 日线 → ArcticDB 库 us_market,按"同一家公司"归并。

    python scripts/arctic_import_us.py --snapshot NAME     # 全量重建(约 200 万行,每次整表重写)并打快照
    python scripts/arctic_import_us.py --check             # 只读盘点
    python scripts/arctic_import_us.py --reconcile         # 只读对账:复权一致性 + 与 us.db 日线比对

- 成分区间 → instrument 见 services/us_universe.py(改名、代码复用两张表)
- 每只股票的价格从候选原始文件里拼:同一代码两源都有的日子用 Tiingo(原始价 + 明确的拆股 / 分红记录),
  其余用 yfinance(按最新代码,通常有全部历史);本公司代码优先于改名前的旧代码。
  (12/4:yfinance 会把分拆悄悄折进历史价却不留拆股记录(HWM 2020 年以前整段 ÷1.304),
  也会把合并换股比例记成拆股(AVB 2026-08-14 记 2.793),按它的拆股还原原始价就错了;Tiingo 这两处都对)
  旧代码只认到改名前一天(之后同名数据多半是别家复用),中间断开 30 天以上的数据段只保留和在册区间重叠的
- 存原始成交价:yfinance 的价、量、分红都按之后的拆股调整过,这里按它的拆股记录还原;
  复权因子由分红和拆股算(与 Yahoo / Tiingo 的复权收盘价比,同一来源内比值应为常数)
- 只写 ArcticDB(config.ARCTIC_URI 的 us_market 库),不写 SQLite;原始数据只在本机使用
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import config  # noqa: E402
from services import arctic_store as st  # noqa: E402
from services import us_universe as uu  # noqa: E402

PT = ZoneInfo("America/Los_Angeles")
DEFAULT_STAGING = Path(config.DATA_DIR) / "staging" / "us"
UNIVERSE, INSTRUMENTS = "universe", "instruments"
PRICE = ["open", "high", "low", "close"]
COLS = PRICE + ["volume", "dividend", "split"]
GAP_DAYS = 30          # 相邻两行隔这么多天以上视为不同数据段(代码复用常见的样子)
FULL_MISSING = 5       # 在册交易日缺这么多天以内算"完整"(停牌等)
MAX_PRICE = 1e5        # 超过视为坏数据(yfinance 的 PARA 有 1 亿美元一股的行)


def log(msg: str) -> None:
    print(f"{datetime.now(PT):%m-%d %H:%M:%S} {msg}", flush=True)


def yf_symbol(t: str) -> str:
    return t.replace(".", "-").upper()


# ── 读原始文件 → 原始价 ─────────────────────────────────────────────────


def load_yf(path: Path) -> pd.DataFrame:
    """yfinance(auto_adjust=False):价、量、分红按之后的拆股调整过 → 按 Stock Splits 还原成当时的数。"""
    d = pd.read_parquet(path)
    d["date"] = pd.to_datetime(d["Date"]).dt.tz_localize(None).dt.normalize()
    d = d.drop_duplicates("date", keep="last").sort_values("date").set_index("date")
    r = d["Stock Splits"].fillna(0).astype(float)
    r = r.where(r > 0, 1.0)
    fut = r[::-1].cumprod()[::-1] / r          # 当天之后的拆股比例连乘
    out = pd.DataFrame(index=d.index)
    for c in PRICE:
        out[c] = d[c.capitalize()].astype(float) * fut
    out["volume"] = d["Volume"].astype(float) / fut
    out["dividend"] = d["Dividends"].fillna(0).astype(float) * fut
    out["split"] = r
    out["adj_src"] = d["Adj Close"].astype(float)
    return out


def load_tiingo(path: Path) -> pd.DataFrame:
    d = pd.read_parquet(path)
    d["date"] = pd.to_datetime(d["date"], utc=True).dt.tz_localize(None).dt.normalize()
    d = d.drop_duplicates("date", keep="last").sort_values("date").set_index("date")
    out = d[PRICE].astype(float).copy()
    out["volume"] = d["volume"].astype(float)
    out["dividend"] = d["divCash"].fillna(0).astype(float)
    s = d["splitFactor"].fillna(1).astype(float)
    out["split"] = s.where(s > 0, 1.0)
    out["adj_src"] = d["adjClose"].astype(float)
    return out


def drop_stale(d: pd.DataFrame) -> pd.DataFrame:
    """去掉"没成交、价格照抄前一天"的行:量 ≤ 1、最高 = 最低 = 前收,且当天没有分红 / 拆股。
    这类行是数据源在退市后 / 上市前 / 停牌期间补出来的(Tiingo 256 行,如 EVHC 退市后 43 天、AVB 2026-08-17;
    yfinance 3787 行,多在上市前,如 SW、FERG、AMCR),留着会变成"在交易、收益为 0"的假数据。"""
    if d.empty:
        return d
    stale = ((d["volume"].fillna(0) <= 1) & (d["high"] == d["low"]) & (d["close"] == d["close"].shift())
             & (d["dividend"] == 0) & (d["split"] == 1))
    return d[~stale]


LOADERS = {"yf": ("prices_yf", load_yf), "tiingo": ("prices_tiingo", load_tiingo)}


def _segments(idx: pd.DatetimeIndex) -> np.ndarray:
    gaps = np.diff(idx.values).astype("timedelta64[D]").astype(int) > GAP_DAYS
    return np.concatenate([[0], np.cumsum(gaps)])


def assemble(inst: str, wins, windows: list[tuple[str, str | None]], staging: Path) -> tuple[pd.DataFrame, list]:
    """候选原始文件 → 一只股票的日线(带来源列)。windows:在册区间 [(start, end|None)]。"""
    lo = pd.Timestamp(min(s for s, _ in windows))
    hi = pd.Timestamp("2262-01-01") if any(e is None for _, e in windows) else pd.Timestamp(max(e for _, e in windows))
    parts, notes = [], []
    for t, last in wins:
        for src, (sub, loader) in LOADERS.items():
            p = staging / sub / f"{yf_symbol(t)}.parquet"
            if not p.exists():
                continue
            d = loader(p)
            bad = d["close"].isna() | (d["close"] <= 0) | (d["close"] > MAX_PRICE)
            if bad.any():
                notes.append(f"{src}:{t} 去掉坏行 {int(bad.sum())}")
                d = d[~bad]
            n0 = len(d)
            d = drop_stale(d)
            if len(d) < n0:
                notes.append(f"{src}:{t} 去掉无成交照抄行 {n0 - len(d)}")
            if last:
                d = d[d.index <= pd.Timestamp(last) + timedelta(days=3)]
            if d.empty:
                continue
            seg = _segments(d.index)
            keep = np.zeros(len(d), bool)
            for k in np.unique(seg):
                m = seg == k
                if d.index[m].max() >= lo and d.index[m].min() <= hi:
                    keep |= m
            if not keep.all():
                notes.append(f"{src}:{t} 丢弃和在册区间不重叠的数据段 {int((~keep).sum())} 行")
            d = d[keep]
            if d.empty:
                continue
            d = d.assign(src=f"{src}:{t}", prio=(0 if t == inst else 2) + (0 if src == "tiingo" else 1))
            parts.append(d)
    if not parts:
        return pd.DataFrame(), notes
    df = pd.concat(parts).reset_index().sort_values(["date", "prio"])
    df = df.drop_duplicates("date", keep="first").set_index("date").drop(columns="prio")
    for i, day, col, v in uu.EVENT_FIXES:
        t = pd.Timestamp(day)
        # 分红清零只在"同一天也记了拆股"时做;比例记反的只在原比例对得上时改(换了数据源、已经是对的就不动)
        wrong = i == inst and t in df.index and (
            df.at[t, "split"] != 1 and df.at[t, "dividend"] > 0 if col == "dividend" else abs(df.at[t, col] * v - 1) < 1e-3)
        if wrong:
            notes.append(f"{day} {col} {float(df.at[t, col]):g} → {v:g}(分拆记录错误)")
            df.at[t, col] = v
    return df, notes


def adj_factor(df: pd.DataFrame) -> pd.Series:
    """后复权因子:除息日乘 前收/(前收 − 分红),拆股日乘拆股比例(同日都有时分红按拆股后口径)。"""
    spl = df["split"].to_numpy()
    div = df["dividend"].to_numpy()
    pc = np.concatenate([[np.nan], df["close"].to_numpy()[:-1]]) / spl
    with np.errstate(divide="ignore", invalid="ignore"):
        f = np.where((div > 0) & (pc > div), spl * pc / (pc - div), spl)
    f[0] = 1.0
    return pd.Series(np.cumprod(f), index=df.index)


def splices(df: pd.DataFrame) -> list[dict]:
    """来源切换处:前后两天收盘价比(扣掉拆股),离 1 太远的要人看。"""
    out = []
    sw = np.flatnonzero(df["src"].to_numpy()[1:] != df["src"].to_numpy()[:-1]) + 1
    for i in sw:
        ratio = df["close"].iloc[i] * df["split"].iloc[i] / df["close"].iloc[i - 1]
        out.append({"date": f"{df.index[i]:%Y-%m-%d}", "from": df["src"].iloc[i - 1], "to": df["src"].iloc[i],
                    "ratio": round(float(ratio), 4)})
    return out


# ── 构建 ─────────────────────────────────────────────────────────────


def calendar(frames: dict[str, pd.DataFrame]) -> pd.DatetimeIndex:
    """交易日 = 至少 1/3 的股票有数据的日子(去掉个别源在节假日的杂行)。"""
    cnt = pd.Series(np.concatenate([f.index.values for f in frames.values() if not f.empty])).value_counts()
    return pd.DatetimeIndex(sorted(cnt[cnt >= max(1, len(frames) // 3)].index))


def build(staging: Path) -> dict:
    comp = pd.read_csv(staging / "sp500" / "components.csv")
    u = uu.build_universe(comp)
    wins = uu.ticker_windows(u)
    frames, notes = {}, {}
    for inst, g in u.groupby("instrument"):
        windows = list(zip(g["start"], g["end"]))
        frames[inst], notes[inst] = assemble(inst, wins[inst], windows, staging)
    cal = calendar(frames)
    since = pd.Timestamp(uu.SINCE)
    rows, daily, adj = [], [], []
    for inst, g in u.groupby("instrument"):
        df = frames[inst]
        need = pd.DatetimeIndex([])
        for s, e in zip(g["start"], g["end"]):
            lo = max(pd.Timestamp(s), since)
            hi = cal[-1] if e is None else min(pd.Timestamp(e), cal[-1])
            need = need.union(cal[(cal >= lo) & (cal <= hi)])
        have = need.intersection(df.index) if not df.empty else pd.DatetimeIndex([])
        missing = len(need) - len(have)
        status = "full" if missing <= FULL_MISSING else ("partial" if len(have) else "none")
        sp = splices(df) if not df.empty else []
        row = {"instrument": inst, "member_tickers": ",".join(dict.fromkeys(",".join(g["member_ticker"]).split(","))),
               "member_days": len(need), "missing_days": missing, "status": status,
               "first": f"{df.index.min():%Y-%m-%d}" if not df.empty else "",
               "last": f"{df.index.max():%Y-%m-%d}" if not df.empty else "",
               "rows": len(df), "sources": ",".join(dict.fromkeys(df["src"])) if not df.empty else "",
               "splices": json.dumps(sp, ensure_ascii=False), "notes": "; ".join(notes[inst])}
        if missing and len(need):
            gap = need.difference(have)
            row["missing_range"] = f"{gap.min():%Y-%m-%d}~{gap.max():%Y-%m-%d}"
        rows.append(row)
        if df.empty:
            continue
        f = adj_factor(df)
        key = pd.MultiIndex.from_arrays([df.index, [inst] * len(df)], names=st.INDEX)
        daily.append(pd.DataFrame(df[COLS].to_numpy(), index=key, columns=COLS))
        adj.append(pd.DataFrame({"adj_factor": f.to_numpy(), "adj_src": df["adj_src"].to_numpy(),
                                 "src": df["src"].to_numpy()}, index=key))
    inst_df = pd.DataFrame(rows).fillna("")
    uni = u.assign(end=u["end"].fillna("")).astype(str)
    return {"universe": uni, "instruments": inst_df, "calendar": cal,
            "daily": pd.concat(daily).sort_index(), "adj": pd.concat(adj).sort_index()}


def graft(b: dict, lib) -> dict:
    """整表重导时保住原始文件末日之后每日追加进来的行:原样接在后面,复权因子按接头那天的比例换算。"""
    od, oa = lib.read(st.DAILY).data, lib.read(st.ADJ).data["adj_factor"]
    last = b["daily"].index.get_level_values(0).max()
    d0, codes = od.index.get_level_values(0), set(b["instruments"]["instrument"])
    ext = od[(d0 > last) & od.index.get_level_values(1).isin(codes)]
    joint = pd.concat([b["adj"]["adj_factor"].rename("new"), oa.rename("old")], axis=1, join="inner")
    k = joint.groupby(level=1).last()                       # 每只最后一个两边都有的日子
    ratio = pd.Series(ext.index.get_level_values(1), index=ext.index).map(k["new"] / k["old"])
    lost = sorted(set(ratio[ratio.isna()].index.get_level_values(1)))
    ext, ratio = ext[ratio.notna()], ratio.dropna()
    adj = pd.DataFrame({"adj_factor": oa.reindex(ext.index) * ratio, "adj_src": np.nan, "src": "每日追加"})
    inst = b["instruments"].set_index("instrument")
    g = pd.Series(ext.index.get_level_values(0), index=ext.index.get_level_values(1)).groupby(level=0)
    for c, n in g.size().items():
        inst.loc[c, "rows"] = int(inst.loc[c, "rows"]) + int(n)
        inst.loc[c, "last"] = f"{g.max()[c]:%Y-%m-%d}"
    return {**b, "daily": pd.concat([b["daily"], ext[COLS]]).sort_index(), "adj": pd.concat([b["adj"], adj]).sort_index(),
            "instruments": inst.reset_index(), "calendar": b["calendar"].union(ext.index.get_level_values(0).unique()),
            "grafted": {"rows": len(ext), "days": int(ext.index.get_level_values(0).nunique()), "lost": lost}}


def diff(b: dict, lib) -> dict:
    """和现有库比(只读):哪些股票多了 / 少了 / 原始行情变了 / 复权涨跌变了。"""
    od, oa = lib.read(st.DAILY).data, lib.read(st.ADJ).data["adj_factor"]
    code = lambda x: set(x.index.get_level_values(1))  # noqa: E731
    j = b["daily"][COLS].join(od[COLS], how="outer", rsuffix="_old")
    same = np.logical_and.reduce([np.isclose(j[c], j[c + "_old"], rtol=1e-9, equal_nan=True) for c in COLS])
    f = pd.concat([b["adj"]["adj_factor"].rename("new"), oa.rename("old")], axis=1, join="inner")
    q = (f["new"] / f["old"]).groupby(level=1)
    adj = sorted(q.max().index[(q.max() / q.min() - 1) > 1e-9])
    both = code(b["daily"]) & code(od)
    return {"only_new": sorted(code(b["daily"]) - code(od)), "only_old": sorted(code(od) - code(b["daily"])),
            "daily_changed": sorted(set(j.index.get_level_values(1)[~same]) & both), "adj_changed": adj,
            "rows": [len(od), len(b["daily"])]}


def write(b: dict, lib, uri=None, snapshot_name: str | None = None) -> dict:
    with st.writer_lock(st.DAILY, st.LIB_US, uri):
        lib.write(st.DAILY, b["daily"].astype("float64"), prune_previous_versions=True)
        lib.write(st.ADJ, b["adj"][["adj_factor"]].astype("float64"), prune_previous_versions=True)
        lib.write(UNIVERSE, b["universe"].reset_index(drop=True), prune_previous_versions=True)
        lib.write(INSTRUMENTS, b["instruments"].astype(str).reset_index(drop=True), prune_previous_versions=True)
        if snapshot_name:
            if snapshot_name in lib.list_snapshots():
                log(f"快照 {snapshot_name} 已存在,不覆盖")
            else:
                lib.snapshot(snapshot_name)
                log(f"已打快照 {snapshot_name}")
    return {"daily_rows": len(b["daily"]), "instruments": len(b["instruments"])}


def summarize(inst: pd.DataFrame, uni: pd.DataFrame, daily_idx: pd.MultiIndex | None = None) -> dict:
    st_cnt = inst["status"].value_counts().to_dict()
    members = inst[inst["member_days"].astype(int) > 0]
    need = members["member_days"].astype(int).sum()
    miss = members["missing_days"].astype(int).sum()
    bad_sp = []
    for r in inst.itertuples():
        for s in json.loads(r.splices or "[]"):
            if abs(np.log(s["ratio"])) > 0.25:
                bad_sp.append({"instrument": r.instrument, **s})
    none = inst[inst["status"] == "none"]
    part = inst[inst["status"] == "partial"].sort_values("missing_days", key=lambda s: s.astype(int), ascending=False)
    res = {
        "instruments": len(inst), "status": st_cnt,
        "member_days": int(need), "missing_member_days": int(miss),
        "member_day_coverage": round(1 - miss / need, 4) if need else None,
        "renamed_merged": int((inst["member_tickers"].str.contains(",")).sum()),
        "sizes": {d: len(uu.members_on(uni.replace({"end": {"": None}}), d))
                  for d in ["2016-01-04", "2020-01-02", "2024-01-02", uu.FJA_LAST, "2026-11-30"]},
        "none": [f"{r.instrument}({r.member_tickers}) {r.member_days}天" for r in none.itertuples()],
        "partial": [f"{r.instrument} 缺{r.missing_days}/{r.member_days} {getattr(r, 'missing_range', '')}"
                    for r in part.itertuples()],
        "suspicious_splices": bad_sp,
    }
    if daily_idx is not None:
        res["daily_rows"] = len(daily_idx)
        res["daily_range"] = f"{daily_idx.get_level_values(0).min():%Y-%m-%d} ~ {daily_idx.get_level_values(0).max():%Y-%m-%d}"
    return res


def print_summary(s: dict) -> None:
    print(f"股票 {s['instruments']} 只(改名归并 {s['renamed_merged']}):{s['status']} · "
          f"在册交易日覆盖 {s['member_day_coverage']}(缺 {s['missing_member_days']} / {s['member_days']})")
    if "daily_rows" in s:
        print(f"日线 {s['daily_rows']} 行 · {s['daily_range']}")
    print(f"成分数:{s['sizes']}")
    print(f"无数据 {len(s['none'])}:{s['none']}")
    print(f"不完整 {len(s['partial'])}(前 15):{s['partial'][:15]}")
    print(f"来源切换处价格跳变 >25% 的 {len(s['suspicious_splices'])}:{s['suspicious_splices'][:10]}")


# ── 只读核对 ───────────────────────────────────────────────────────────


def check(lib) -> int:
    for sym in (st.DAILY, st.ADJ, UNIVERSE, INSTRUMENTS):
        if not lib.has_symbol(sym):
            print(f"us_market 里没有 {sym}")
            return 1
    inst = lib.read(INSTRUMENTS).data
    uni = lib.read(UNIVERSE).data
    idx = lib.read(st.DAILY, columns=[]).data.index
    s = summarize(inst, uni, idx)
    per = pd.Series(idx.get_level_values(1)).value_counts()
    exp = inst.set_index("instrument")["rows"].astype(int)
    exp = exp[exp > 0]
    bad = (per.reindex(exp.index).fillna(0).astype(int) != exp).sum()
    adj_n = len(lib.read(st.ADJ, columns=[]).data)
    print(f"ArcticDB {lib.name} · 行数与股票表一致:{'是' if bad == 0 else f'否({bad} 只不符)'} · 复权因子 {adj_n} 行")
    print_summary(s)
    return 0 if bad == 0 and adj_n == len(idx) else 1


def reconcile_adj(adj: pd.DataFrame, daily: pd.DataFrame, tol: float = 1e-3) -> dict:
    """同一来源(同一原始文件)内:来源复权收盘价 / (原始收盘价 × 后复权因子) 应为常数。"""
    x = adj.join(daily[["close"]])
    x = x[x["adj_src"].notna() & (x["adj_src"] > 0)]
    r = x["adj_src"] / (x["close"] * x["adj_factor"])
    g = r.groupby([x.index.get_level_values(1), x["src"]])
    disp = (g.max() / g.min() - 1).rename("disp")
    worst = disp.sort_values(ascending=False)
    return {"groups": len(disp), "over_tol": int((disp > tol).sum()), "tol": tol,
            "worst": [f"{i[0]}[{i[1]}] {v:.4f}" for i, v in worst.head(10).items()]}


def reconcile_sqlite(path: str, daily: pd.DataFrame, inst: pd.DataFrame) -> dict:
    """与 us.db us_daily_quotes 比收盘价。us.db 混着 Tiingo(原始价)和 yfinance(拆股调整价)。"""
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    q = pd.read_sql("SELECT ticker, trade_date, close FROM us_daily_quotes WHERE trade_date >= '2015-01-01'", con)
    con.close()
    q["ts_code"] = q["ticker"].str.replace("-", ".", regex=False).str.upper()
    q["trade_date"] = pd.to_datetime(q["trade_date"])
    q = q.set_index(["trade_date", "ts_code"])["close"]
    d = daily[["close", "split"]].copy()
    # 当天之后的拆股连乘(每只股票内):原始价 / fut = 调整到现在的价
    sp = d["split"].groupby(level=1)
    d["fut"] = sp.transform(lambda s: s[::-1].cumprod()[::-1]) / d["split"]
    j = d.join(q.rename("sq"), how="inner").dropna(subset=["sq"])
    raw_eq = np.isclose(j["sq"], j["close"], rtol=1e-3, atol=0.006)
    adj_eq = np.isclose(j["sq"], j["close"] / j["fut"], rtol=1e-3, atol=0.006)
    kind = np.where(raw_eq, "raw", np.where(adj_eq, "split_adjusted", "other"))
    other = j[kind == "other"]
    by_inst = pd.Series(other.index.get_level_values(1)).value_counts().head(10).to_dict()
    return {"both": len(j), "kinds": pd.Series(kind).value_counts().to_dict(),
            "instruments_compared": int(j.index.get_level_values(1).nunique()),
            "other_by_instrument": by_inst,
            "examples_other": [f"{i[1]} {i[0]:%Y-%m-%d} us.db={r.sq} arctic={r.close:.4f}"
                               for i, r in other.head(8).iterrows()]}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--staging", default=str(DEFAULT_STAGING))
    ap.add_argument("--uri", default=None, help="默认 config.ARCTIC_URI")
    ap.add_argument("--snapshot", default=None, help="导入后打快照(名字)")
    ap.add_argument("--check", action="store_true", help="只读盘点")
    ap.add_argument("--reconcile", action="store_true", help="只读对账")
    ap.add_argument("--us-sqlite", default=getattr(config, "US_DB_PATH", None))
    ap.add_argument("--report", default=None, help="结果另存 JSON")
    ap.add_argument("--dry-run", action="store_true", help="只构建和汇总,不写库")
    ap.add_argument("--keep-appended", action="store_true", help="库已在用:重导时接上每日追加的行,并先列出和现有库的差别")
    ap.add_argument("--backup", default=None, help="写之前先给现有库打快照(名字)")
    args = ap.parse_args()
    staging = Path(args.staging)
    if args.check or args.reconcile:
        lib = st.get_library(st.LIB_US, args.uri, create=False)
        if args.check:
            return check(lib)
        daily = lib.read(st.DAILY).data
        adj = lib.read(st.ADJ).data
        b = build(staging)          # adj_src / src 不入库,对账时从原始文件重算(只读)
        res = {"adj": reconcile_adj(b["adj"].join(adj, rsuffix="_db")[["adj_factor_db", "adj_src", "src"]]
                                    .rename(columns={"adj_factor_db": "adj_factor"}), daily)}
        print(f"[对账] 复权一致性:{res['adj']}")
        if args.us_sqlite and os.path.exists(args.us_sqlite):
            res["us_db"] = reconcile_sqlite(args.us_sqlite, daily, lib.read(INSTRUMENTS).data)
            print(f"[对账] us.db:{res['us_db']}")
        if args.report:
            Path(args.report).write_text(json.dumps(res, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        return 0
    t0 = time.time()
    log(f"开始 · {staging} → {args.uri or config.ARCTIC_URI} / {st.LIB_US}")
    b = build(staging)
    s = summarize(b["instruments"], b["universe"], b["daily"].index)
    print_summary(s)
    if args.keep_appended:
        old = st.get_library(st.LIB_US, args.uri, create=False)
        b = graft(b, old)
        s["grafted"], s["diff"] = b["grafted"], diff(b, old)
        print(f"接上每日追加:{s['grafted']}")
        print(f"和现有库的差别:{json.dumps(s['diff'], ensure_ascii=False)}")
    elif not args.dry_run and args.uri is None and st.get_library(st.LIB_US).has_symbol(st.DAILY):
        log("库里已有美股行情,整表覆盖会丢掉每日追加的行:请加 --keep-appended")
        return 1
    if not args.dry_run:
        lib = st.get_library(st.LIB_US, args.uri)
        if args.backup:
            lib.snapshot(args.backup)
            log(f"写之前已打快照 {args.backup}")
        s["written"] = write(b, lib, args.uri, args.snapshot)
    s["secs"] = round(time.time() - t0)
    if args.report:
        Path(args.report).write_text(json.dumps(s, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    log(f"全部完成 · {s.get('written', '未写库(--dry-run)')} · {s['secs']}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
