"""P1 三大报表 + 财务指标:Tushare 原始 parquet → ArcticDB、时点查询、SQLite 对账。

不联网、不依赖真实库:ArcticDB 用 mem://,原始文件和 SQLite 都在临时目录里按 Tushare 字段造。
"""
from __future__ import annotations

import os
import sqlite3
import sys
import uuid

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

pytest.importorskip("arcticdb")

import scripts.arctic_import_fin as imp  # noqa: E402
from services import cn_fundamentals as fin  # noqa: E402

URI = "mem://"


@pytest.fixture
def lib():
    import arcticdb
    from arcticdb import LibraryOptions

    ac = arcticdb.Arctic(URI)  # 每个实例是独立的内存库
    return ac.get_library(f"t{uuid.uuid4().hex[:8]}", create_if_missing=True,
                          library_options=LibraryOptions(dynamic_schema=True))


def inc(ts, end, ann, f_ann, rev, flag=1, rt="1", n_income=None, total_rev=None):
    """一行 income_vip(字段名同 Tushare;日期是 YYYYMMDD 字符串,update_flag 有时是数字)。"""
    return {"ts_code": ts, "ann_date": ann, "f_ann_date": f_ann, "end_date": end, "report_type": rt,
            "comp_type": "1", "end_type": "4" if end.endswith("1231") else "1", "basic_eps": 0.5,
            "total_revenue": total_rev if total_rev is not None else rev * 1.02, "revenue": rev,
            "operate_profit": rev * 0.2, "n_income": n_income if n_income is not None else rev * 0.1,
            "n_income_attr_p": rev * 0.09, "update_flag": flag}


def ind(ts, end, ann, roe, flag="1"):
    """一行 fina_indicator_vip(没有 f_ann_date / report_type)。"""
    return {"ts_code": ts, "ann_date": ann, "end_date": end, "roe": roe, "roa": roe / 2,
            "grossprofit_margin": 30.0, "netprofit_margin": 10.0, "debt_to_assets": 40.0,
            "current_ratio": 1.5, "update_flag": flag}


def write_staging(root, name, rows):
    """按报告期分文件写,和 stage3_download.download_fin 的目录结构一致。"""
    df = pd.DataFrame(rows)
    for p, g in df.groupby("end_date"):
        d = root / "fin" / name
        d.mkdir(parents=True, exist_ok=True)
        g.to_parquet(d / f"{p}.parquet", index=False)


# 600519.SH 2023 年报:4/20 首次披露营收 100,6/10 更正为 120(Tushare 给两行:update_flag 0 / 1,f_ann_date 不同)
# 2024 一季报 4/25 披露、半年报 8/28 披露;000001.SZ 一季报 4/30 才披露
INCOME = [
    inc("600519.SH", "20231231", "20240420", "20240420", 100.0, flag=0),
    inc("600519.SH", "20231231", "20240420", "20240610", 120.0, flag=1),
    inc("600519.SH", "20240331", "20240425", "20240425", 30.0),
    inc("600519.SH", "20240630", "20240828", "20240828", 70.0),
    inc("600519.SH", "20240331", "20240425", "20240425", 999.0, rt="2"),  # 单季口径,默认不用
    inc("000001.SZ", "20231231", "20240315", "20240315", 500.0),
    inc("000001.SZ", "20240331", "20240430", "20240430", 140.0),
]


def load(lib, tmp_path, name="income", rows=INCOME):
    write_staging(tmp_path, name, rows)
    res, df = imp.import_statement(name, tmp_path, lib, uri=URI)
    return res, df


def test_converter_types_and_versions():
    df, info = fin.from_tushare_fin(pd.DataFrame(INCOME + [INCOME[0]]), "income")  # 末行是完全重复
    assert info["exact_dups"] == 1 and len(df) == len(INCOME)
    assert list(df.index.names) == ["known_date", "ts_code"] and df.index.is_monotonic_increasing
    for c in ("revenue", "total_revenue", "basic_eps", "n_income"):
        assert df[c].dtype == np.float64
    for c in ("end_date", "ann_date", "f_ann_date"):
        assert str(df[c].dtype).startswith("datetime64")
    assert set(df["update_flag"]) == {"0", "1"} and set(df["report_type"]) == {"1", "2"}  # 数字 → 字符串
    # 更正版本的 known_date 是更正日(f_ann_date),原始版本是首次公告日
    v = df.reset_index()
    v = v[(v["ts_code"] == "600519.SH") & (v["end_date"] == pd.Timestamp("2023-12-31")) & (v["report_type"] == "1")]
    assert sorted(v["known_date"].dt.strftime("%Y%m%d")) == ["20240420", "20240610"]
    assert info["known_src"] == {"ann_date": 6, "f_ann_date": 1}


def test_known_date_conservative_when_dates_missing():
    raw = pd.DataFrame([inc("A.SZ", "20240630", None, None, 1.0), inc("B.SZ", "20240930", "20241030", "20241020", 1.0)])
    df, info = fin.from_tushare_fin(raw, "income")
    r = df.reset_index().set_index("ts_code")
    assert r.loc["A.SZ", "known_date"] == pd.Timestamp("2024-08-31") and r.loc["A.SZ", "known_src"] == "deadline"
    assert r.loc["B.SZ", "known_date"] == pd.Timestamp("2024-10-30")  # 取较晚的那个,宁晚勿早


def test_known_date_before_period_end_is_fixed():
    """公告日早于报告期末是源数据错误(实测 603400.SH 2026 中报):按法定截止日。"""
    raw = pd.DataFrame([inc("C.SH", "20260630", "20260422", None, 1.0)])
    df, info = fin.from_tushare_fin(raw, "income")
    r = df.reset_index().iloc[0]
    assert r["known_date"] == pd.Timestamp("2026-08-31") and r["known_src"] == "deadline_fix"
    assert info["known_before_end"] == 1


def test_pit_correction_before_and_after(lib, tmp_path):
    load(lib, tmp_path)
    q = lambda d: fin.pit_fundamentals(d, codes=["600519"], fields=["revenue"], period="20231231", lib=lib)  # noqa: E731
    assert q("20240501").loc["600519.SH", "revenue"] == 100.0       # 更正前:旧值
    assert q("20240609").loc["600519.SH", "revenue"] == 100.0
    assert q("20240610").loc["600519.SH", "revenue"] == 120.0       # 更正当日起:新值(含当日)
    r = q("20241231").loc["600519.SH"]
    assert r["revenue"] == 120.0 and r["update_flag"] == "1" and r["known_src"] == "f_ann_date"
    h = fin.history("600519", lib=lib)
    assert len(h) == 5 and h["end_date"].is_monotonic_increasing    # 全部版本(含单季口径)都在
    assert list(h.loc[h["end_date"] == "2023-12-31", "revenue"]) == [100.0, 120.0]


def test_pit_nothing_before_first_announcement(lib, tmp_path):
    load(lib, tmp_path)
    assert fin.pit_fundamentals("20240419", codes=["600519.SH"], lib=lib).empty
    r = fin.pit_fundamentals("20240419", fields=["revenue"], lib=lib)
    assert list(r.index) == ["000001.SZ"]                            # 3/15 已披露的那只能查到
    assert fin.pit_fundamentals("20240101", lib=lib).empty


def test_pit_latest_announced_period(lib, tmp_path):
    load(lib, tmp_path)
    r = fin.pit_fundamentals("2024-04-26", fields=["revenue"], lib=lib)
    assert r.loc["600519.SH", "end_date"] == pd.Timestamp("2024-03-31") and r.loc["600519.SH", "revenue"] == 30.0  # 不是单季的 999
    assert r.loc["000001.SZ", "end_date"] == pd.Timestamp("2023-12-31")  # 一季报 4/30 才披露
    r = fin.pit_fundamentals("2024-09-01", fields=["revenue"], lib=lib)
    assert r.loc["600519.SH", "end_date"] == pd.Timestamp("2024-06-30") and r.loc["000001.SZ", "revenue"] == 140.0
    # 半年报之后再查 2023 年报,仍是更正后的值;不过滤 report_type 时一季报取到同日披露的单季行
    assert fin.pit_fundamentals("2024-09-01", period="20231231", fields=["revenue"], lib=lib).loc["600519.SH", "revenue"] == 120.0
    assert fin.pit_fundamentals("2024-04-26", codes=["600519"], fields=["revenue"], report_types=None,
                                lib=lib).loc["600519.SH", "revenue"] == 999.0
    assert fin.pit_fundamentals("2024-04-26", lookback_days=5, lib=lib).index.tolist() == ["600519.SH"]
    with pytest.raises(KeyError):
        fin.pit_fundamentals("2024-04-26", fields=["no_such_field"], lib=lib)


def test_restated_report_type_4_is_newer_version(lib, tmp_path):
    rows = INCOME + [inc("000001.SZ", "20231231", "20250320", "20250320", 520.0, rt="4")]  # 次年年报里重述上年数
    load(lib, tmp_path, rows=rows)
    q = lambda d: fin.pit_fundamentals(d, codes=["000001"], period="20231231", fields=["revenue"], lib=lib)  # noqa: E731
    assert q("20250319").loc["000001.SZ", "revenue"] == 500.0 and q("20250320").loc["000001.SZ", "revenue"] == 520.0


def test_fina_indicator_borrows_income_correction_date(lib, tmp_path):
    _, income = load(lib, tmp_path)
    rows = [ind("600519.SH", "20231231", "20240420", 10.0, flag="0"),
            ind("600519.SH", "20231231", "20240420", 12.0, flag="1"),  # 更正后的指标,公告日没变
            ind("000001.SZ", "20231231", "20240315", 8.0, flag="1")]
    res, _ = load(lib, tmp_path, "fina_indicator", rows)
    assert res["known_date_from_income"] == 1
    q = lambda d: fin.pit_fundamentals(d, statement="fina_indicator", period="20231231", fields=["roe"], lib=lib)  # noqa: E731
    assert q("20240501").loc["600519.SH", "roe"] == 10.0
    assert q("20240610").loc["600519.SH", "roe"] == 12.0 and q("20240610").loc["600519.SH", "known_src"] == "income"
    assert q("20240316").loc["000001.SZ", "roe"] == 8.0           # 没有更正:用自己的公告日


def test_reimport_keeps_old_versions_and_check(lib, tmp_path, capsys):
    res, _ = load(lib, tmp_path)
    assert res["versions"] == len(INCOME) and res["written"]
    # 重拉最近一期:Tushare 只给更正后的那行,另加一期新报表;旧版本不能丢
    for f in (tmp_path / "fin" / "income").glob("*.parquet"):
        f.unlink()
    write_staging(tmp_path, "income", [INCOME[1], inc("600519.SH", "20240930", "20241030", "20241030", 110.0)])
    res, _ = imp.import_statement("income", tmp_path, lib, uri=URI)
    assert res["kept_old"] == len(INCOME) - 1 and res["new_versions"] == 1 and res["unchanged"] == 1
    assert res["rows_after"] == len(INCOME) + 1
    assert fin.pit_fundamentals("20240501", codes=["600519"], period="20231231", lib=lib).loc["600519.SH", "revenue"] == 100.0
    # 同一个版本键数值变了:新的覆盖旧的,计入 changed
    write_staging(tmp_path, "income", [{**INCOME[1], "revenue": 121.0}])
    res, _ = imp.import_statement("income", tmp_path, lib, uri=URI)
    assert res["changed"] == 1 and res["rows_after"] == len(INCOME) + 1
    # 盘点:income 正常;其他三类还没导入
    assert imp.check(tmp_path, lib) == 3
    out = capsys.readouterr().out
    assert "income: 4 期" in out and "行数少于文件 0" in out and "库里多出的旧版本" in out


def test_dry_run_writes_nothing(lib, tmp_path):
    write_staging(tmp_path, "income", INCOME)
    res, _ = imp.import_statement("income", tmp_path, lib, dry_run=True, uri=URI)
    assert res["versions"] == len(INCOME) and not lib.has_symbol("fin_income")


def test_classify_fin_mismatch():
    z = np.array([1e8, 1e8, 1e8, 100.0, 5.0, 1e8, 1e8, 1e8, 1e8, 0.123, np.nan])
    x = np.array([1e8 + 0.004, 1e4, 1.0, 1.0, -5.0, 1.02e8, 9e7, 0.0, 7e7, np.nan, 3.0])
    alt = {"total_revenue": np.full(len(z), 1.02e8)}
    ver = np.zeros(len(z), dtype=bool)
    ver[6] = True
    cats = imp.classify_fin_mismatch(x, z, alt, ver, np.zeros(len(z), dtype=bool))
    assert list(cats) == ["rounded", "unit_wan", "unit_yi", "percent", "sign", "alt:total_revenue", "version",
                          "sqlite_zero", "other", "sqlite_null", "arctic_null"]


def test_reconcile_against_sqlite(tmp_path, lib):
    load(lib, tmp_path)
    write_staging(tmp_path, "fina_indicator", [ind("600519.SH", "20231231", "20240420", 12.0)])
    imp.import_statement("fina_indicator", tmp_path, lib, uri=URI)
    db = tmp_path / "afr.db"
    conn = sqlite3.connect(db)
    conn.executescript("""
        CREATE TABLE stocks (id INTEGER PRIMARY KEY, code TEXT);
        CREATE TABLE financial_reports (stock_id INTEGER, report_date TEXT, period_end_date TEXT, report_type TEXT,
            revenue REAL, operating_revenue REAL, net_profit REAL, net_profit_parent REAL, total_assets REAL);
        CREATE TABLE financial_indicators (stock_id INTEGER, calc_date TEXT, roe REAL, roa REAL);
        INSERT INTO stocks VALUES (1, '600519'), (2, '000001');
    """)
    conn.executemany("INSERT INTO financial_reports VALUES (?,?,?,?,?,?,?,?,?)", [
        (1, "2024-04-20", "2023-12-31", "annual", 100.0, None, 12.0, None, None),     # 营收 = 更正前版本
        (1, "2024-04-25", "2024-03-31", "quarterly", 30.0, 30.6, 3.0, None, None),    # 一致
        (1, "2024-08-28", "2024-06-30", "q2", 71.4, 70.0, 0.0007, None, None),          # 营收 = 营业总收入;净利润 万元
        (2, "2023-12-31", "2023-12-31", "annual", 0.0, None, 50.0, None, None),        # 0 / 报告日 = 报告期末(早于公告)
        (2, "2024-04-30", "2024-03-31", "quarterly", 77.0, None, 14.0, None, None),    # 解释不了
        (2, "2022-04-30", "2022-12-31", "annual", 1.0, None, None, None, None),        # 库里没有这期(在范围外,不读)
    ])
    conn.executemany("INSERT INTO financial_indicators VALUES (?,?,?,?)", [(1, "2023-12-31", 12.0, 0.06)])
    conn.commit()
    conn.close()
    r = imp.reconcile(str(db), lib)
    rev = r["financial_reports"]["revenue"]
    assert rev["compared"] == 5 and rev["match"] == 1
    assert rev["by_kind"] == {"version": 1, "alt:total_revenue": 1, "sqlite_zero": 1, "other": 1}
    assert rev["unexplained"] == 1 and rev["examples_unexplained"][0][:3] == ["000001.SZ", "20240331", "quarterly"]
    assert r["financial_reports"]["net_profit"]["by_kind"].get("unit_wan") == 1
    assert r["financial_reports"]["total_assets"]["skipped"]                      # 资产负债表还没导入
    assert r["financial_indicators"]["roe"]["match"] == 1
    assert r["financial_indicators"]["roa"]["by_kind"] == {"percent": 1}         # SQLite 0.06 vs Tushare 6(%)
    assert r["report_date"]["before_first_known"] == 1 and r["report_date"]["by_kind"]["period_end"] == 1
    assert r["periods"]["sqlite_only"] == 0
    assert r["unexplained"]["financial_reports.revenue"] == 1
