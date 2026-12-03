"""阶段 3 · P9 历史行业 + P10 指数历史成分 + 历史 ST:Tushare 原始文件 → ArcticDB 库 cn_market。

    python scripts/arctic_import_ref.py --snapshot NAME     # 全量重建并打快照(每次整表重写,数据量小)
    python scripts/arctic_import_ref.py --dry-run           # 只读原始文件、构建、汇总,不写库
    python scripts/arctic_import_ref.py --check             # 只读盘点:库 vs 原始文件、指数成分数、行业 / ST 覆盖
    python scripts/arctic_import_ref.py --reconcile         # 只读对账:行业 / ST / 指数成分 vs SQLite

原始文件(scripts/stage3_download.py --sets sw,index_weight,namechange,默认 data/staging/tushare/):
  sw/classify_SW2014.parquet、classify_SW2021.parquet   index_classify(L1–L3)
  sw/member_Y.parquet、member_N.parquet                 index_member_all(当前 / 已调出,in_date / out_date)
  index_weight/<指数>/<YYYYMM>.parquet                  index_weight(月度成分和权重)
  namechange/<YYYY>.parquet                             namechange(历史名称,推出 ST 区间)

symbol 布局和区间边界约定见 services/cn_reference.py。只写 ArcticDB,不写 SQLite;对账以只读方式打开 SQLite。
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

import pandas as pd

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import config  # noqa: E402
from services import arctic_store as st  # noqa: E402
from services import cn_reference as ref  # noqa: E402

CN = ZoneInfo("Asia/Shanghai")
SETS = ("sw", "index_weight", "namechange")
SET_SYMBOLS = {"sw": (ref.SW_CLASSIFY, ref.SW_MEMBER), "index_weight": (ref.INDEX_WEIGHT,),
               "namechange": (ref.NAMECHANGE,)}
DEFAULT_STAGING = Path(config.DATA_DIR) / "staging" / "tushare"

# SQLite 里能当指数成分参照的:概念板块快照(同花顺 / 东财)、ETF 前十大持仓(只有十几只,只查"持仓 ⊂ 成分")
BOARD_INDEX = {"883300.TI": "000300.SH", "BK0500.DC": "000300.SH", "883304.TI": "000905.SH", "BK0701.DC": "000905.SH"}
ST_BOARDS = ("885699.TI", "BK0511.DC")  # 同花顺"ST板块"、东财"ST股"
ETF_INDEX = {"510300": "000300.SH", "510310": "000300.SH", "159919": "000300.SH", "510500": "000905.SH",
             "512100": "000852.SH", "515800": "000906.SH"}
NEAR_DAYS = 10  # ST 状态在对账日前后这么多天内变过 → 归为时点差异


def log(msg: str) -> None:
    print(f"{datetime.now(CN):%m-%d %H:%M:%S} {msg}", flush=True)


# ── 构建 / 写入 ────────────────────────────────────────────────────────


def build(staging: Path, sets=SETS) -> dict:
    """读原始文件 → {symbol: DataFrame},另带 stats。"""
    out: dict = {"frames": {}, "stats": {}}
    if "sw" in sets:
        classify, member, s = ref.load_staging_sw(staging)
        out["frames"][ref.SW_CLASSIFY], out["frames"][ref.SW_MEMBER] = classify, member
        out["stats"]["sw"] = s
    if "index_weight" in sets:
        w = ref.load_staging_index_weight(staging)
        out["frames"][ref.INDEX_WEIGHT] = w
        out["stats"]["index_weight"] = index_weight_stats(w)
    if "namechange" in sets:
        nc, s = ref.load_staging_namechange(staging)
        out["frames"][ref.NAMECHANGE] = nc
        out["stats"]["namechange"] = s
    return out


def index_weight_stats(w: pd.DataFrame) -> dict:
    """每个指数:期数、首末日期、成分数与定义不符的期、权重和偏离 100 超过 1 的期、首末之间缺的月份。"""
    res = {}
    if w.empty:
        return res
    d = w.reset_index()
    for code, g in d.groupby("index_code"):
        per = g.groupby("trade_date").agg(n=("ts_code", "size"), wsum=("weight", "sum"))
        size = ref.INDEX_SIZE.get(code)
        bad_n = per[per["n"] != size] if size else per.iloc[0:0]
        bad_w = per[(per["wsum"] - 100).abs() > 1]
        months = pd.period_range(per.index.min(), per.index.max(), freq="M")
        have = set(per.index.to_period("M"))
        res[code] = {
            "dates": len(per), "first": per.index.min().strftime("%Y%m%d"), "last": per.index.max().strftime("%Y%m%d"),
            "members_min": int(per["n"].min()), "members_max": int(per["n"].max()),
            "size_mismatch": len(bad_n),
            "size_mismatch_examples": [[i.strftime("%Y%m%d"), int(n)] for i, n in bad_n["n"].head(5).items()],
            "weight_sum_off": len(bad_w),
            "months_with_several_dates": int(per.index.to_period("M").value_counts().gt(1).sum()),
            "missing_months": [str(m) for m in months if m not in have][:12],
        }
    return res


def write(frames: dict, lib, uri=None) -> dict:
    res = {}
    for sym, df in frames.items():
        with st.writer_lock(sym, uri=uri):
            lib.write(sym, df, prune_previous_versions=True)
        res[sym] = len(df)
        log(f"[{sym}] 写入 {len(df)} 行")
    ref.clear_cache()
    return res


# ── 盘点(只读)──────────────────────────────────────────────────────


def check(staging: Path, lib, sets=SETS, day=None) -> int:
    """库里每个 symbol 的行数 vs 原始文件重建结果;指数成分数;行业 / ST 覆盖抽查。返回问题数。"""
    bad = 0
    b = build(staging, sets)
    day = ref._day(day or datetime.now(CN).strftime("%Y%m%d"))
    for s in sets:
        for sym in SET_SYMBOLS[s]:
            want = b["frames"][sym]
            if not lib.has_symbol(sym):
                print(f"{sym}: 库里还没有 · 原始文件构建 {len(want)} 行")
                bad += 1
                continue
            have = lib.read(sym).data
            ok = len(have) == len(want)
            print(f"{sym}: 库里 {len(have)} 行 · 原始文件构建 {len(want)} 行{'' if ok else ' · 行数不符'}")
            bad += not ok
    if "index_weight" in sets and lib.has_symbol(ref.INDEX_WEIGHT):
        for code, s in index_weight_stats(lib.read(ref.INDEX_WEIGHT).data).items():
            size_ex = f"(如 {s['size_mismatch_examples']})" if s["size_mismatch"] else ""
            miss_ex = f"(如 {s['missing_months'][:3]})" if s["missing_months"] else ""
            print(f"  {code}: {s['dates']} 期({s['first']} ~ {s['last']})· 成分数 {s['members_min']}–{s['members_max']}"
                  f" · 与定义({ref.INDEX_SIZE.get(code, '?')})不符 {s['size_mismatch']} 期{size_ex}"
                  f" · 权重和偏离 100 {s['weight_sum_off']} 期 · 缺月 {len(s['missing_months'])}{miss_ex}")
            bad += bool(s["size_mismatch"] or s["missing_months"])
            m = ref.index_members(code, day, lib)
            print(f"  {code} {day:%Y%m%d} 成分 {len(m)} 只(取 {m['trade_date'].iloc[0]:%Y%m%d} 那一期)" if len(m)
                  else f"  {code} {day:%Y%m%d} 没有成分")
    if "sw" in sets and lib.has_symbol(ref.SW_MEMBER):
        s = b["stats"]["sw"]
        print(f"  申万成员:分类归属 {s.get('src')} · 区间重叠 {s.get('overlap')}"
              f"(其中下一段调入日 = 本段调出日 {s.get('next_in_eq_out')})· 调出早于调入 {s.get('out_before_in')}")
        for src in ref.SW_SRCS:
            print(f"  {src} {day:%Y%m%d} 有行业的股票 {len(ref.sw_industry_on(day, src, lib=lib))} 只")
        bad += bool(s.get("out_before_in"))
    if "namechange" in sets and lib.has_symbol(ref.NAMECHANGE):
        s = b["stats"]["namechange"]
        print(f"  名称变更:{s.get('stocks')} 只 · ST 区间 {s.get('st_rows')} 段 / {s.get('st_stocks')} 只"
              f" · 推断 {s.get('inferred')} · {day:%Y%m%d} ST {len(ref.st_on(day, lib=lib))} 只")
    return bad


# ── 对账(只读 SQLite)───────────────────────────────────────────────


def _sqlite_ro(path: str) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=30)


def _has_table(conn, name: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def norm_ind(x) -> str:
    """行业名比较用:去空白、罗马数字级别后缀(Ⅱ / Ⅲ / II / III)。"""
    s = str(x or "").strip().replace("　", "").replace(" ", "")
    for suf in ("Ⅲ", "Ⅱ", "III", "II"):
        if s.endswith(suf):
            return s[: -len(suf)]
    return s


def classify_industry(level: int, x, z, upper_names: list, hist: set, sw2014: set, sw_names: set,
                      alias: dict) -> str:
    """SQLite(x)与 ArcticDB SW2021(z)某一级行业名不同的原因。

    - sqlite_empty / arctic_missing:一边没有
    - name_format:只差空白或 Ⅱ/Ⅲ 后缀
    - filled_from_upper:SQLite 缺下级时用上级名填(tushare_backfill_industries 的做法)
    - stale:SQLite 是这只股票以前的 SW2021 行业(之后调整过,SQLite 没更新)
    - sw2014:SQLite 是 SW2014 口径的名称
    - alias:按 industry_aliases 换算后一致(一级)
    - non_sw_name:SQLite 不是任何申万行业名(来自别的数据源)
    - other:解释不了
    """
    nx = norm_ind(x)
    if not nx:
        return "sqlite_empty"
    if z is None or not norm_ind(z):
        return "arctic_missing"
    if nx == norm_ind(z):
        return "name_format"
    if level > 1 and nx in {norm_ind(u) for u in upper_names if u}:
        return "filled_from_upper"
    if nx in hist:
        return "stale"
    if nx in sw2014:
        return "sw2014"
    if level == 1 and norm_ind(alias.get(str(x).strip())) == norm_ind(z):
        return "alias"
    if nx not in sw_names:
        return "non_sw_name"
    return "other"


def reconcile_industry(conn, lib, day: pd.Timestamp, examples: int) -> dict:
    stocks = pd.read_sql("SELECT id, code, is_active, industry_sw, industry_sw2, industry_sw3 FROM stocks", conn)
    stocks["ts_code"] = st.to_ts_codes(stocks["code"])
    alias = dict(pd.read_sql("SELECT raw_name, industry_sw FROM industry_aliases", conn).values) \
        if _has_table(conn, "industry_aliases") else {}
    cur = ref.sw_industry_on(day, "SW2021", lib=lib)
    members = ref._table(ref.SW_MEMBER, lib)
    classify = ref._table(ref.SW_CLASSIFY, lib)
    hist = {(s, lv): {} for s in ref.SW_SRCS for lv in ref.LEVELS}
    for (src, code), g in members.groupby(["src", "ts_code"]):
        for lv in ref.LEVELS:
            hist[(src, lv)][code] = {norm_ind(v) for v in g[f"{lv}_name"] if v}
    names = {(s, i + 1): {norm_ind(v) for v in classify.loc[(classify["src"] == s) & (classify["level"] == f"L{i + 1}"),
                                                             "industry_name"] if v}
             for s in ref.SW_SRCS for i in range(3)}
    res = {"stocks": len(stocks), "with_sw2021_on_day": int(stocks["ts_code"].isin(cur.index).sum()),
           "arctic_only_stocks": int((~cur.index.isin(stocks["ts_code"])).sum()), "by_level": {}}
    for i, (scol, lv) in enumerate(zip(("industry_sw", "industry_sw2", "industry_sw3"), ref.LEVELS), start=1):
        kinds: dict[str, int] = {}
        ex, match = [], 0
        for r in stocks.itertuples(index=False):
            x = getattr(r, scol)
            row = cur.loc[r.ts_code] if r.ts_code in cur.index else None
            z = None if row is None else row[f"{lv}_name"]
            if x is not None and z is not None and str(x).strip() == str(z).strip():
                match += 1
                continue
            upper = [] if row is None else [row[f"{u}_name"] for u in ref.LEVELS[: i - 1]]
            h = hist[("SW2021", lv)].get(r.ts_code, set())
            old = hist[("SW2014", lv)].get(r.ts_code, set()) | (names[("SW2014", i)] - names[("SW2021", i)])
            k = classify_industry(i, x, z, upper, h, old, names[("SW2021", i)] | names[("SW2014", i)], alias)
            kinds[k] = kinds.get(k, 0) + 1
            if k == "other" and len(ex) < examples:
                ex.append([r.ts_code, x, z, bool(r.is_active)])
        res["by_level"][lv] = {"match": match, "kinds": kinds, "unexplained": kinds.get("other", 0),
                               "examples_unexplained": ex}
    return res


def _st_changes(nc: pd.DataFrame) -> dict[str, list[pd.Timestamp]]:
    """每只股票 ST 状态翻转的日期(某段开始日,和上一段 is_st 不同)。"""
    out = {}
    for code, g in nc.groupby("ts_code", sort=False):
        flip = g["is_st"].ne(g["is_st"].shift()) & g["start_date"].notna()
        out[code] = list(g.loc[flip, "start_date"])
        ends = g.loc[g["is_st"] & g["end_date"].notna(), "end_date"] + timedelta(days=1)
        out[code] += list(ends)
    return out


def classify_st(code: str, day: pd.Timestamp, sqlite_name, nc_by_code: dict, flips: dict, active: bool) -> str:
    """SQLite 与 ArcticDB 对某股票某日是否 ST 判断不同的原因。

    - no_namechange:namechange 里没有这只股票(2015 年前就 ST 且之后没改过名,或原始文件缺)
    - change_nearby:前后 NEAR_DAYS 天内 ST 状态变过(SQLite 名称更新时点不同)
    - sqlite_name_stale:SQLite 的名称是这只股票别的时候的名称
    - inactive:SQLite 里已停用(退市等),名称停在当时
    - other:解释不了
    """
    g = nc_by_code.get(code)
    if g is None:
        return "no_namechange"
    if any(abs((f - day).days) <= NEAR_DAYS for f in flips.get(code, [])):
        return "change_nearby"
    if sqlite_name:
        act = g[ref._active(g, "start_date", "end_date", day)]
        cur = set(act["name"].dropna())
        if sqlite_name not in cur and sqlite_name in set(g["name"].dropna()):
            return "sqlite_name_stale"
    if not active:
        return "inactive"
    return "other"


def _count(kinds: dict, k: str) -> None:
    kinds[k] = kinds.get(k, 0) + 1


def reconcile_st(conn, lib, day: pd.Timestamp, examples: int) -> dict:
    nc = ref._table(ref.NAMECHANGE, lib)
    if nc.empty:
        return {"error": "ArcticDB 没有 namechange"}
    by_code = {c: g for c, g in nc.groupby("ts_code", sort=False)}
    flips = _st_changes(nc)
    stocks = pd.read_sql("SELECT id, code, name, is_active FROM stocks", conn)
    stocks["ts_code"] = st.to_ts_codes(stocks["code"])
    id2 = stocks.set_index("id")
    res = {}

    def compare(rows, label):
        """rows: [(ts_code, day, sqlite_is_st, sqlite_name, active)]"""
        kinds, ex = {}, []
        n = agree = 0
        cache: dict = {}
        for code, d, s_st, s_name, active in rows:
            n += 1
            if d not in cache:
                cache[d] = set(ref.st_on(d, lib=lib))
            a_st = code in cache[d]
            if a_st == s_st:
                agree += 1
                continue
            side = "sqlite_st_only" if s_st else "arctic_st_only"
            k = f"{side}:{classify_st(code, d, s_name, by_code, flips, active)}"
            _count(kinds, k)
            if k.endswith(":other") and len(ex) < examples:
                ex.append([code, d.strftime("%Y%m%d"), s_name, ref.name_on(code, d, lib)])
        res[label] = {"rows": n, "agree": agree, "kinds": kinds,
                      "unexplained": sum(v for k, v in kinds.items() if k.endswith(":other")),
                      "examples_unexplained": ex}

    # 1. stocks.name(当前名称)vs 对账日
    compare([(r.ts_code, day, bool(ref.st_type_of(r.name)), r.name, bool(r.is_active))
             for r in stocks.itertuples(index=False)], "stocks_name")
    # 2. risk_flags 里按名称打的 ST 标记(只有"是 ST"的记录)
    if _has_table(conn, "risk_flags"):
        f = pd.read_sql("SELECT stock_id, flag_date, detail FROM risk_flags WHERE flag_type='st'", conn)
        rows = []
        for r in f.itertuples(index=False):
            if r.stock_id not in id2.index:
                continue
            s = id2.loc[r.stock_id]
            name = str(r.detail or "").split(":", 1)[-1].strip() or None
            rows.append((s["ts_code"], ref._day(str(r.flag_date)[:10]), True, name, bool(s["is_active"])))
        compare(rows, "risk_flags")
    # 3. 概念板块"ST板块 / ST股"快照:板块里的应当都是 ST。板块远不全(开发机库里同花顺 27 只、东财 2 只),
    #    只查"板块 ⊂ ArcticDB 当日 ST 名单",另报当日 ST 总数作参考
    if _has_table(conn, "stock_concept_boards"):
        b = pd.read_sql("SELECT stock_id, bk_code, fetched_date FROM stock_concept_boards WHERE bk_code IN (?, ?)",
                        conn, params=ST_BOARDS)
        for (bk, fd), g in b.groupby(["bk_code", "fetched_date"]):
            d = ref._day(str(fd)[:10])
            in_board = sorted({id2.loc[i, "ts_code"] for i in g["stock_id"] if i in id2.index})
            label = f"board_{bk}_{d:%Y%m%d}"
            compare([(c, d, True, None, True) for c in in_board], label)
            res[label]["arctic_st_total"] = len(ref.st_on(d, lib=lib))
    return res


def reconcile_index(conn, lib, examples: int) -> dict:
    if not lib.has_symbol(ref.INDEX_WEIGHT):
        return {"error": "ArcticDB 没有 index_weight"}
    res = {}
    stocks = pd.read_sql("SELECT id, code FROM stocks", conn)
    id2ts = dict(zip(stocks["id"], st.to_ts_codes(stocks["code"])))
    dates = {c: ref.index_dates(c, lib=lib) for c in set(BOARD_INDEX.values()) | set(ETF_INDEX.values())}

    def adjacent(code: str, used: pd.Timestamp, day: pd.Timestamp) -> set:
        """所用那一期的前一期、后一期(含对账日之后的第一期)的成分。"""
        ds = dates.get(code, [])
        pick = set()
        if used in ds:
            i = ds.index(used)
            pick |= {ds[j] for j in (i - 1, i + 1) if 0 <= j < len(ds)}
        later = [x for x in ds if x > day]
        if later:
            pick.add(later[0])
        out = set()
        for x in pick:
            out |= set(ref.index_members(code, x, lib)["ts_code"])
        return out

    def compare(sqlite_set: set, code: str, day: pd.Timestamp, label: str, subset_only: bool = False):
        m = ref.index_members(code, day, lib)
        if m.empty:
            res[label] = {"error": f"{code} 在 {day:%Y%m%d} 之前没有成分数据"}
            return
        used = m["trade_date"].iloc[0]
        arc = set(m["ts_code"])
        adj = adjacent(code, used, day)
        kinds, ex = {}, []
        diffs = [("sqlite_only", c) for c in sorted(sqlite_set - arc)]
        if not subset_only:
            diffs += [("arctic_only", c) for c in sorted(arc - sqlite_set)]
        for side, c in diffs:
            k = f"{side}:{'adjacent_period' if c in adj else 'other'}"
            _count(kinds, k)
            if k.endswith(":other") and len(ex) < examples:
                ex.append([side, c])
        res[label] = {"index": code, "day": day.strftime("%Y%m%d"), "used_period": used.strftime("%Y%m%d"),
                      "sqlite": len(sqlite_set), "arctic": len(arc), "both": len(sqlite_set & arc), "kinds": kinds,
                      "unexplained": sum(v for k, v in kinds.items() if k.endswith(":other")),
                      "examples_unexplained": ex}

    if _has_table(conn, "stock_concept_boards"):
        ph = ",".join("?" * len(BOARD_INDEX))
        b = pd.read_sql(f"SELECT stock_id, bk_code, fetched_date FROM stock_concept_boards WHERE bk_code IN ({ph})",
                        conn, params=list(BOARD_INDEX))
        for (bk, fd), g in b.groupby(["bk_code", "fetched_date"]):
            s = {id2ts[i] for i in g["stock_id"] if i in id2ts}
            d = ref._day(str(fd)[:10])
            compare(s, BOARD_INDEX[bk], d, f"board_{bk}_{d:%Y%m%d}")
    if _has_table(conn, "etf_holdings"):
        ph = ",".join("?" * len(ETF_INDEX))
        e = pd.read_sql(f"SELECT code, end_date, symbol FROM etf_holdings WHERE code IN ({ph})", conn,
                        params=list(ETF_INDEX))
        for (code, ed), g in e.groupby(["code", "end_date"]):
            compare(set(g["symbol"].astype(str).str.upper()), ETF_INDEX[code], ref._day(str(ed)),
                    f"etf_{code}_{ed}", subset_only=True)
    return res


def reconcile(sqlite_path: str, lib, day=None, examples: int = 5) -> dict:
    """行业 / ST / 指数成分 vs SQLite(只读)。各类差异按原因归类,验收看 unexplained。"""
    day = ref._day(day or datetime.now(CN).strftime("%Y%m%d"))
    conn = _sqlite_ro(sqlite_path)
    try:
        out = {"day": day.strftime("%Y%m%d")}
        out["industry"] = reconcile_industry(conn, lib, day, examples) if lib.has_symbol(ref.SW_MEMBER) \
            else {"error": "ArcticDB 没有 sw_member"}
        out["st"] = reconcile_st(conn, lib, day, examples)
        out["index"] = reconcile_index(conn, lib, examples)
    finally:
        conn.close()
    un = {}
    for lv, v in out["industry"].get("by_level", {}).items():
        un[f"industry_{lv}"] = v["unexplained"]
    for part in ("st", "index"):
        for k, v in out[part].items():
            if isinstance(v, dict) and "unexplained" in v:
                un[f"{part}_{k}"] = v["unexplained"]
    out["unexplained"] = un
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--staging", default=str(DEFAULT_STAGING))
    ap.add_argument("--uri", default=None, help="默认 config.ARCTIC_URI")
    ap.add_argument("--sets", default=",".join(SETS))
    ap.add_argument("--snapshot", default=None, help="导入后打快照(名字)")
    ap.add_argument("--dry-run", action="store_true", help="只构建和汇总,不写库")
    ap.add_argument("--check", action="store_true", help="只读盘点")
    ap.add_argument("--reconcile", action="store_true", help="只读对账 SQLite")
    ap.add_argument("--date", default=None, help="盘点 / 对账用的日期 YYYYMMDD,默认今天(北京)")
    ap.add_argument("--sqlite", default=config.DB_PATH)
    ap.add_argument("--report", default=None, help="汇总 / 对账结果另存 JSON")
    a = ap.parse_args()

    staging = Path(a.staging)
    sets = [s.strip() for s in a.sets.split(",") if s.strip()]
    bad = [s for s in sets if s not in SETS]
    if bad:
        print(f"未知数据集 {bad},可选 {SETS}")
        return 2
    log(f"ArcticDB {a.uri or config.ARCTIC_URI} · 原始文件 {staging}")
    if a.dry_run:
        b = build(staging, sets)
        res = {"rows": {k: len(v) for k, v in b["frames"].items()}, "stats": b["stats"]}
        print(json.dumps(res, ensure_ascii=False, indent=1, default=str))
        if a.report:
            Path(a.report).write_text(json.dumps(res, ensure_ascii=False, indent=1, default=str))
        return 0
    lib = st.get_library(uri=a.uri)
    if a.check:
        return 1 if check(staging, lib, sets, a.date) else 0
    if a.reconcile:
        r = reconcile(a.sqlite, lib, a.date)
        print(json.dumps(r, ensure_ascii=False, indent=1, default=str))
        if a.report:
            Path(a.report).write_text(json.dumps(r, ensure_ascii=False, indent=1, default=str))
        return 0
    t0 = time.time()
    b = build(staging, sets)
    empty = [k for k, v in b["frames"].items() if v.empty]
    if empty:
        print(f"原始文件为空,不写:{empty}(检查 --staging 目录)")
        return 1
    res = write(b["frames"], lib, a.uri)
    if a.snapshot:
        st.snapshot(a.snapshot, lib)
        log(f"已打快照 {a.snapshot}")
    log(f"全部完成 · {json.dumps(res, ensure_ascii=False)} · {time.time() - t0:.0f}s")
    print(json.dumps(b["stats"], ensure_ascii=False, indent=1, default=str))
    if a.report:
        Path(a.report).write_text(json.dumps({"rows": res, "stats": b["stats"]}, ensure_ascii=False, indent=1,
                                             default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
