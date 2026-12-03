"""P1 第 5 条 · 三大报表 + 财务指标全字段:Tushare 原始 parquet → ArcticDB(库 cn_market)。

    python scripts/arctic_import_fin.py                    # 导入四类报表(与库里已有版本合并)
    python scripts/arctic_import_fin.py --dry-run          # 只转换、统计,不写
    python scripts/arctic_import_fin.py --check            # 只读盘点:ArcticDB vs 原始文件,逐报告期比行数
    python scripts/arctic_import_fin.py --reconcile        # 只读对账:ArcticDB vs SQLite financial_reports / financial_indicators

- 原始文件:data/staging/tushare/fin/{income,balancesheet,cashflow,fina_indicator}/<报告期>.parquet
  (scripts/stage3_download.py --sets fin)
- 只写 ArcticDB(config.ARCTIC_URI),不写 SQLite;对账以只读方式打开 SQLite
- 每类报表一个 symbol,整表重写一次(约几十万行,几秒):库里已有、这次文件里没有的版本保留
  (财报重拉后 Tushare 可能只给更正后的版本,旧版本不能丢);--replace 则只用文件里的
- 版本 / 时点规则见 services/cn_fundamentals.py
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import config  # noqa: E402
from services import arctic_store as st  # noqa: E402
from services import cn_fundamentals as fin  # noqa: E402

CN = ZoneInfo("Asia/Shanghai")
DEFAULT_STAGING = Path(config.DATA_DIR) / "staging" / "tushare"
ORDER = ("income", "balancesheet", "cashflow", "fina_indicator")  # fina_indicator 借用利润表的更正日,放最后

# 对账:SQLite financial_reports 列 → (报表, ArcticDB 列, 口径相近的备选列)
RECON_REPORTS = {
    "revenue": ("income", "revenue", ("total_revenue",)),
    "operating_revenue": ("income", "total_revenue", ("revenue",)),
    "net_profit": ("income", "n_income", ("n_income_attr_p",)),
    "net_profit_parent": ("income", "n_income_attr_p", ("n_income",)),
    "operating_profit": ("income", "operate_profit", ()),
    "eps": ("income", "basic_eps", ("diluted_eps",)),
    "total_assets": ("balancesheet", "total_assets", ()),
    "total_liabilities": ("balancesheet", "total_liab", ()),
    "total_equity": ("balancesheet", "total_hldr_eqy_exc_min_int", ("total_hldr_eqy_inc_min_int",)),
    "operating_cf": ("cashflow", "n_cashflow_act", ()),
}
# SQLite financial_indicators(calc_date = 报告期)列 → fina_indicator 列
RECON_INDICATORS = {
    "roe": ("fina_indicator", "roe", ("roe_waa", "roe_dt")),
    "roa": ("fina_indicator", "roa", ()),
    "gross_margin": ("fina_indicator", "grossprofit_margin", ()),
    "net_margin": ("fina_indicator", "netprofit_margin", ()),
    "debt_to_equity": ("fina_indicator", "debt_to_assets", ()),
    "current_ratio": ("fina_indicator", "current_ratio", ()),
}


def log(msg: str) -> None:
    print(f"{datetime.now(CN):%m-%d %H:%M:%S} {msg}", flush=True)


def staging_periods(staging: Path, name: str, start: str | None, end: str | None) -> dict[str, Path]:
    files = {p.stem: p for p in (staging / "fin" / name).glob("*.parquet")}
    return {d: p for d, p in sorted(files.items()) if (not start or d >= start) and (not end or d <= end)}


def load_staging(name: str, staging: Path, start=None, end=None) -> tuple[pd.DataFrame, dict, dict[str, int]]:
    """读某类报表的全部原始文件并转换。返回 (数据, 转换统计, 每期去重后行数)。"""
    files = staging_periods(staging, name, start, end)
    if not files:
        return fin.from_tushare_fin(pd.DataFrame(), name)[0], {"raw_rows": 0, "files": 0}, {}
    import warnings

    with warnings.catch_warnings():  # 拼接含全空列的文件时 pandas 的 FutureWarning
        warnings.simplefilter("ignore", FutureWarning)
        raw = pd.concat([pd.read_parquet(p) for p in files.values()], ignore_index=True)
    df, info = fin.from_tushare_fin(raw, name)
    info["files"] = len(files)
    per = df["end_date"].dt.strftime("%Y%m%d").value_counts().to_dict() if len(df) else {}
    return df, info, per


def read_symbol(lib, name: str) -> pd.DataFrame | None:
    sym = fin.symbol_for(name)
    return lib.read(sym).data if lib.has_symbol(sym) else None


def import_statement(name: str, staging: Path, lib, start=None, end=None, replace: bool = False,
                     dry_run: bool = False, uri=None, income: pd.DataFrame | None = None) -> tuple[dict, pd.DataFrame]:
    t0 = time.time()
    sym = fin.symbol_for(name)
    df, info, _ = load_staging(name, staging, start, end)
    if name == "fina_indicator":
        if income is None:
            income = read_symbol(lib, "income")
        df, borrowed = fin.apply_correction_dates(df, income)
        info["known_date_from_income"] = borrowed
        if income is None:
            log("[fina_indicator] 库里还没有利润表,更正后的指标无法借用更正日(先导入 income)")
    log(f"[{name}] 原始 {info.get('files', 0)} 期 {info['raw_rows']} 行 → {len(df)} 个版本 · {info}")
    res = {"symbol": sym, **info, "versions": len(df)}
    if df.empty:
        return {**res, "written": False, "secs": round(time.time() - t0, 1)}, df
    with st.writer_lock(sym, uri=uri):
        existing = None if replace else read_symbol(lib, name)
        merged, mstats = fin.merge_versions(existing, df)
        res.update(mstats)
        res["rows_after"] = len(merged)
        res["multi_version_periods"] = int(merged.reset_index().duplicated(["ts_code", "end_date"]).sum())
        if not dry_run:
            lib.write(sym, merged, prune_previous_versions=True)
    res.update(written=not dry_run, secs=round(time.time() - t0, 1))
    log(f"[{name}] {'(dry-run)' if dry_run else '已写入'} {res}")
    return res, merged


def check(staging: Path, lib, start=None, end=None) -> int:
    """盘点:每类报表逐报告期比原始文件(去重后)版本数和库里行数;库里少 = 有问题,多 = 保留的旧版本。"""
    bad = 0
    for name in ORDER:
        sym = fin.symbol_for(name)
        files = staging_periods(staging, name, start, end)
        if not lib.has_symbol(sym):
            print(f"{name}: 库里还没有 · 原始文件 {len(files)} 期")
            bad += 1
            continue
        a = lib.read(sym, columns=["end_date", "known_src"]).data.reset_index()
        cnt = a["end_date"].dt.strftime("%Y%m%d").value_counts()
        _, info, per = load_staging(name, staging, start, end)
        miss = [p for p in files if p not in cnt.index]
        fewer = [(p, n, int(cnt.get(p, 0))) for p, n in sorted(per.items()) if cnt.get(p, 0) < n]
        more = sum(int(cnt.get(p, 0)) - n for p, n in per.items() if cnt.get(p, 0) > n)
        early = int((a["known_date"] < a["end_date"]).sum())
        multi = int(a.duplicated(["ts_code", "end_date"]).sum())
        src = a["known_src"].value_counts().to_dict()
        lo, hi = (cnt.index.min(), cnt.index.max()) if len(cnt) else ("-", "-")
        print(f"{name}: {len(cnt)} 期({lo} ~ {hi})· {len(a)} 行 · {a['ts_code'].nunique()} 只 · 原始文件 {len(files)} 期"
              f" · 未导入 {len(miss)}{f'(如 {miss[:3]})' if miss else ''}"
              f" · 行数少于文件 {len(fewer)}{f'(如 {fewer[:3]})' if fewer else ''}"
              f" · 库里多出的旧版本 {more} · 同期多版本 {multi} · known_date 早于报告期 {early}"
              f" · known_date 来源 {src} · 版本键冲突 {info.get('key_conflicts', 0)}")
        bad += bool(miss or fewer or early)
    return bad


# ── 对账 ─────────────────────────────────────────────────────────────


def classify_fin_mismatch(x: np.ndarray, z: np.ndarray, alts: dict[str, np.ndarray] | None = None,
                          version: np.ndarray | None = None, other_rt: np.ndarray | None = None) -> np.ndarray:
    """SQLite(x)与 ArcticDB 最新版本(z)不符的归类,返回每行类别。

    - rounded:差在 0.005 或相对 1e-4 以内(另一路数据源保留位数少)
    - unit_wan / unit_yi:SQLite 单位是万元 / 亿元
    - percent:一边是百分数一边是小数
    - sign:符号相反
    - alt:<列>:与口径相近的另一列相同(如营业收入 vs 营业总收入、归母 vs 含少数股东)
    - version:与同一报告期另一个版本相同(更正前 / 后)
    - other_report_type:与同一报告期其他报表类型(单季、母公司、调整前)相同
    - sqlite_zero:SQLite 存 0(某些写入路径空值写成 0)
    - sqlite_null / arctic_null;other:解释不了
    """
    out = np.full(len(x), "other", dtype=object)

    def close(a, b):
        with np.errstate(invalid="ignore"):
            return np.isclose(a, b, rtol=1e-4, atol=0.005)

    with np.errstate(invalid="ignore"):
        rules = [("rounded", close(x, z)), ("unit_wan", close(x * 1e4, z)), ("unit_yi", close(x * 1e8, z)),
                 ("percent", close(x * 100, z) | close(x, z * 100)), ("sign", close(-x, z) & (x != 0))]
    for k, v in (alts or {}).items():
        rules.append((f"alt:{k}", close(x, v)))
    if version is not None:
        rules.append(("version", version))
    if other_rt is not None:
        rules.append(("other_report_type", other_rt))
    rules.append(("sqlite_zero", (x == 0) & (z != 0)))
    for cat, m in reversed(rules):  # 倒序覆盖:前面的规则优先
        out[m] = cat
    out[np.isnan(x) & ~np.isnan(z)] = "sqlite_null"
    out[~np.isnan(x) & np.isnan(z)] = "arctic_null"
    return out


def _sqlite_ro(path: str) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=30)


def _latest(df: pd.DataFrame) -> pd.DataFrame:
    """每个 (ts_code, end_date) 当前最新版本(合并口径),同 pit_fundamentals 的排序规则。"""
    d = df
    if "report_type" in d.columns:
        d = d[d["report_type"].isin(fin.DEFAULT_REPORT_TYPES)]
    order = ["ts_code"] + [c for c in fin._SORT if c in d.columns]
    d = d.sort_values(order, na_position="first", kind="mergesort")
    return d.groupby(["ts_code", "end_date"], sort=False).tail(1).set_index(["ts_code", "end_date"])


def _match_other_versions(keys: pd.DataFrame, x: np.ndarray, allv: pd.DataFrame,
                          col: str) -> tuple[np.ndarray, np.ndarray]:
    """x 是否等于同一报告期的其他版本:合并口径的(version)/ 其他报表类型的(other_report_type)。"""
    q = keys.assign(_x=x, _i=np.arange(len(keys)))
    m = q.merge(allv[["ts_code", "end_date", col, "_family"]], on=["ts_code", "end_date"])
    with np.errstate(invalid="ignore"):
        hit = np.isclose(m["_x"].to_numpy(dtype="float64"), m[col].to_numpy(dtype="float64"), rtol=1e-4, atol=0.005)
    m = m[hit]
    ver = np.zeros(len(keys), dtype=bool)
    ort = np.zeros(len(keys), dtype=bool)
    ver[m.loc[m["_family"], "_i"].to_numpy()] = True
    ort[m.loc[~m["_family"], "_i"].to_numpy()] = True
    return ver, ort


def _compare(sq: pd.DataFrame, spec: dict, arc: dict[str, pd.DataFrame], examples: int) -> dict:
    """sq:SQLite 行(列 ts_code, end_date, stype 及字段);arc:报表名 → 全部版本(reset_index 后)。"""
    out = {}
    for scol, (stmt, acol, alts) in spec.items():
        a = arc.get(stmt)
        if a is None or acol not in a.columns or scol not in sq.columns:
            out[scol] = {"skipped": f"缺 {stmt}.{acol}" if a is not None else f"库里没有 {stmt}"}
            continue
        a = a.assign(_family=a["report_type"].isin(fin.DEFAULT_REPORT_TYPES) if "report_type" in a.columns else True)
        lat = _latest(a)
        keys = pd.MultiIndex.from_frame(sq[["ts_code", "end_date"]])
        has = keys.isin(lat.index)
        s = sq[has]
        k = keys[has]
        x = s[scol].to_numpy(dtype="float64")
        z = lat[acol].reindex(k).to_numpy(dtype="float64")
        nx, nz = np.isnan(x), np.isnan(z)
        bad = ~(np.isclose(x, z, rtol=1e-6, atol=1e-9) | (nx & nz))
        idx = np.flatnonzero(bad)
        res = {"compared": int(len(s)), "match": int(len(s) - len(idx)), "mismatch": int(len(idx)),
               "no_arctic_period": int((~has).sum()), "by_kind": {}, "by_sqlite_type": {}, "examples_unexplained": []}
        if len(idx):
            kk = s.iloc[idx][["ts_code", "end_date"]].reset_index(drop=True)
            altv = {c: lat[c].reindex(k[idx]).to_numpy(dtype="float64") for c in alts if c in lat.columns}
            ver, ort = _match_other_versions(kk, x[idx], a, acol)
            cats = classify_fin_mismatch(x[idx], z[idx], altv, ver, ort)
            res["by_kind"] = {c: int(n) for c, n in pd.Series(cats).value_counts().items()}
            st_ = s.iloc[idx]["stype"].to_numpy()
            res["by_sqlite_type"] = {t: {c: int(n) for c, n in pd.Series(cats[st_ == t]).value_counts().items()}
                                     for t in sorted(set(st_))}
            for j in np.flatnonzero(cats == "other")[:examples]:
                r = s.iloc[idx[j]]
                res["examples_unexplained"].append([r["ts_code"], r["end_date"].strftime("%Y%m%d"), r["stype"],
                                                    None if nx[idx[j]] else float(x[idx[j]]),
                                                    None if nz[idx[j]] else float(z[idx[j]])])
        res["unexplained"] = res["by_kind"].get("other", 0)
        out[scol] = res
    return out


def _report_date_check(sq: pd.DataFrame, inc: pd.DataFrame | None) -> dict:
    """SQLite report_date(当作披露日用)对比 ArcticDB 的公告日:早于首次公告 = SQLite 侧可能有未来函数。"""
    if inc is None or "report_date" not in sq.columns:
        return {"skipped": True}
    a = inc
    if "report_type" in a.columns:
        a = a[a["report_type"].isin(fin.DEFAULT_REPORT_TYPES)]
    g = a.groupby(["ts_code", "end_date"])
    first = g["known_date"].min()
    anns = g["ann_date"].agg(lambda s: set(s.dropna())) if "ann_date" in a.columns else None
    fanns = g["f_ann_date"].agg(lambda s: set(s.dropna())) if "f_ann_date" in a.columns else None
    keys = pd.MultiIndex.from_frame(sq[["ts_code", "end_date"]])
    has = keys.isin(first.index)
    s, k = sq[has], keys[has]
    rd = pd.to_datetime(s["report_date"].astype(str).str[:10], errors="coerce").to_numpy()
    fk = first.reindex(k).to_numpy()
    cats = np.full(len(s), "other", dtype=object)
    ann_l = anns.reindex(k).tolist() if anns is not None else [set()] * len(s)
    fann_l = fanns.reindex(k).tolist() if fanns is not None else [set()] * len(s)
    ped = s["end_date"].to_numpy()
    for i in range(len(s)):
        r = pd.Timestamp(rd[i]) if not pd.isna(rd[i]) else None
        if r is None:
            cats[i] = "null"
        elif r in (ann_l[i] or set()):
            cats[i] = "ann_date"
        elif r in (fann_l[i] or set()):
            cats[i] = "f_ann_date"
        elif r == pd.Timestamp(ped[i]):
            cats[i] = "period_end"
        elif r < pd.Timestamp(fk[i]):
            cats[i] = "earlier"
        else:
            cats[i] = "later"
    early = np.array([not pd.isna(rd[i]) and rd[i] < fk[i] for i in range(len(s))], dtype=bool)
    return {"compared": int(len(s)), "by_kind": {c: int(n) for c, n in pd.Series(cats).value_counts().items()},
            "before_first_known": int(early.sum()),
            "before_first_known_by_sqlite_type": {t: int(n) for t, n in s[early]["stype"].value_counts().items()}}


def reconcile(sqlite_path: str, lib, start=None, end=None, examples: int = 5) -> dict:
    """ArcticDB vs SQLite financial_reports / financial_indicators,按 (股票, 报告期) 比关键字段。

    ArcticDB 侧取每个报告期当前最新的合并口径版本;SQLite 同一报告期可能有多行(report_type
    quarterly / q1 / annual 等来自不同写入路径),每行单独比,结果按 SQLite report_type 再分一次。
    """
    conn = _sqlite_ro(sqlite_path)
    stocks = pd.read_sql("SELECT id, code FROM stocks", conn)
    id2ts = dict(zip(stocks["id"], st.to_ts_codes(stocks["code"])))
    arc = {}
    for name in ORDER:
        d = read_symbol(lib, name)
        if d is not None:
            arc[name] = d.reset_index()
    if not arc:
        conn.close()
        return {"error": "ArcticDB 里还没有报表 symbol"}
    ends = pd.concat([d["end_date"] for d in arc.values()])
    lo = pd.Timestamp(start) if start else ends.min()
    hi = pd.Timestamp(end) if end else ends.max()

    def load(sql: str, date_col: str) -> pd.DataFrame:
        q = pd.read_sql(sql, conn, params=(lo.strftime("%Y-%m-%d"), hi.strftime("%Y-%m-%d") + " 99"))
        q["ts_code"] = q["stock_id"].map(id2ts)
        q["end_date"] = pd.to_datetime(q[date_col].astype(str).str[:10], errors="coerce")
        return q.dropna(subset=["ts_code", "end_date"])

    rep = load("SELECT * FROM financial_reports WHERE period_end_date BETWEEN ? AND ?", "period_end_date")
    rep = rep.rename(columns={"report_type": "stype"})
    ind = load("SELECT * FROM financial_indicators WHERE calc_date BETWEEN ? AND ?", "calc_date")
    ind["stype"] = "indicator"
    conn.close()

    akeys = set()
    for d in arc.values():
        akeys |= set(zip(d["ts_code"], d["end_date"]))
    skeys = set(zip(rep["ts_code"], rep["end_date"]))
    known_ts = set(id2ts.values())
    a_only = [k for k in akeys - skeys if k[0] in known_ts]
    reports = _compare(rep, RECON_REPORTS, arc, examples)
    indicators = _compare(ind, RECON_INDICATORS, arc, examples)
    return {
        "range": [lo.strftime("%Y%m%d"), hi.strftime("%Y%m%d")],
        "sqlite_rows": {"financial_reports": int(len(rep)), "financial_indicators": int(len(ind)),
                        "financial_reports_by_type": {k: int(v) for k, v in rep["stype"].value_counts().items()}},
        "periods": {"both": len(akeys & skeys), "sqlite_only": len(skeys - akeys),
                    "arctic_only_known_stock": len(a_only), "arctic_only_unknown_stock": len(akeys - skeys) - len(a_only),
                    "examples_sqlite_only": [[t, d.strftime("%Y%m%d")] for t, d in sorted(skeys - akeys)[:examples]]},
        "financial_reports": reports,
        "financial_indicators": indicators,
        "report_date": _report_date_check(rep, arc.get("income")),
        "unexplained": {**{f"financial_reports.{c}": v.get("unexplained", 0) for c, v in reports.items()},
                        **{f"financial_indicators.{c}": v.get("unexplained", 0) for c, v in indicators.items()}},
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--staging", default=str(DEFAULT_STAGING))
    ap.add_argument("--uri", default=None, help="默认 config.ARCTIC_URI")
    ap.add_argument("--statements", default=",".join(ORDER))
    ap.add_argument("--start", default=None, help="报告期起 YYYYMMDD")
    ap.add_argument("--end", default=None, help="报告期止 YYYYMMDD")
    ap.add_argument("--replace", action="store_true", help="不合并库里已有版本,只用这次的文件")
    ap.add_argument("--dry-run", action="store_true", help="只转换和统计,不写")
    ap.add_argument("--snapshot", default=None, help="导入后打快照(名字)")
    ap.add_argument("--check", action="store_true", help="只读盘点")
    ap.add_argument("--reconcile", action="store_true", help="只读对账 SQLite")
    ap.add_argument("--sqlite", default=config.DB_PATH)
    ap.add_argument("--report", default=None, help="导入 / 对账结果另存 JSON")
    a = ap.parse_args()

    staging = Path(a.staging)
    lib = st.get_library(uri=a.uri)
    log(f"ArcticDB {a.uri or config.ARCTIC_URI} · 原始文件 {staging / 'fin'}")
    if a.check:
        return 1 if check(staging, lib, a.start, a.end) else 0
    if a.reconcile:
        r = reconcile(a.sqlite, lib, a.start, a.end)
        print(json.dumps(r, ensure_ascii=False, indent=1, default=str))
        if a.report:
            Path(a.report).write_text(json.dumps(r, ensure_ascii=False, indent=1, default=str))
        return 0
    names = [s.strip() for s in a.statements.split(",") if s.strip()]
    bad = [s for s in names if s not in fin.STATEMENTS]
    if bad:
        print(f"未知报表 {bad},可选 {list(fin.STATEMENTS)}")
        return 2
    names = [n for n in ORDER if n in names]
    t0 = time.time()
    res, income = {}, None
    for n in names:
        res[n], df = import_statement(n, staging, lib, a.start, a.end, a.replace, a.dry_run, a.uri, income)
        if n == "income" and not df.empty:
            income = df
    if a.snapshot and not a.dry_run:
        st.snapshot(a.snapshot, lib)
        log(f"已打快照 {a.snapshot}")
    if a.report:
        Path(a.report).write_text(json.dumps(res, ensure_ascii=False, indent=1, default=str))
    log(f"全部完成 · {json.dumps(res, ensure_ascii=False, default=str)} · {time.time() - t0:.0f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
