"""财报同步:ArcticDB → SQLite;备份 / 恢复;资产负债率口径。"""
import sqlite3
from datetime import date

import pandas as pd
import pytest

from services import fin_sync as fs


@pytest.fixture
def conn():
    c = sqlite3.connect(":memory:")
    num = ", ".join(f"{x} REAL" for x in fs.REPORT_COLS)
    c.executescript(f"""
        CREATE TABLE stocks (id INTEGER PRIMARY KEY, code TEXT, is_active INTEGER);
        INSERT INTO stocks VALUES (1,'600519',1),(2,'000001',1),(3,'000002',0);
        CREATE TABLE financial_reports (id INTEGER PRIMARY KEY AUTOINCREMENT, stock_id INTEGER, report_date TEXT,
            period_end_date TEXT, report_type TEXT, {num}, UNIQUE(stock_id, period_end_date, report_type));
        CREATE TABLE financial_indicators (id INTEGER PRIMARY KEY AUTOINCREMENT, stock_id INTEGER, calc_date TEXT,
            {", ".join(f"{x} REAL" for x in fs.INDICATOR_COLS)}, interest_coverage_ratio REAL, UNIQUE(stock_id, calc_date));
        INSERT INTO financial_indicators (stock_id, calc_date, interest_coverage_ratio) VALUES (1,'2026-06-30',6.25);
        INSERT INTO financial_reports (stock_id, report_date, period_end_date, report_type, revenue, net_profit)
            VALUES (1,'2026-08-01','2026-06-30','quarterly',90,50);
    """)
    return c


def _fake_pit(as_of, fields=None, statement="income", period=None, lib=None):
    if period != "20260630":
        return pd.DataFrame()
    vals = {"income": {"revenue": 100.0, "n_income": None}, "balancesheet": {"total_assets": 900.0},
            "cashflow": {"n_cashflow_act": 40.0}, "fina_indicator": {"roe": 20.0, "debt_to_assets": 41.8}}[statement]
    rows = [{"ts_code": t, "ann_date": pd.Timestamp("2026-08-20"), **{f: vals.get(f) for f in fields}}
            for t in ("600519.SH", "000001.SZ", "000002.SZ", "999999.SH")]
    if statement == "fina_indicator":
        rows[1].update({f: None for f in fields})  # 没有任何指标的不建空行
    return pd.DataFrame(rows).set_index("ts_code")


@pytest.fixture
def rows(conn, monkeypatch):
    monkeypatch.setattr("services.cn_fundamentals.pit_fundamentals", _fake_pit)
    return fs.build_rows(conn, ["20260331", "20260630"])


def _dump(c):
    return [sorted(map(tuple, c.execute(f"SELECT * FROM {t}"))) for t in ("financial_reports", "financial_indicators")]


def test_recent_periods():
    assert fs.recent_periods(3, date(2026, 12, 20)) == ["20260331", "20260630", "20260930"]
    assert fs.recent_periods(2, date(2026, 3, 31)) == ["20251231", "20260331"]


def test_build_only_active_and_no_empty_rows(rows):
    assert {r["stock_id"] for r in rows["reports"]} == {1, 2}
    assert [r["stock_id"] for r in rows["indicators"]] == [1]
    assert rows["indicators"][0]["debt_to_equity"] == 41.8
    assert rows["reports"][0]["report_type"] == "quarterly" and rows["reports"][0]["report_date"] == "2026-08-20"


def test_diff_apply_restore(conn, rows):
    before = _dump(conn)
    d = {s["table"]: s for s in fs.diff(conn, rows)}
    assert (d["financial_reports"]["new"], d["financial_reports"]["changed"]) == (1, 1)
    assert (d["financial_indicators"]["new"], d["financial_indicators"]["filled"]) == (0, 2)
    fs.apply(conn, rows, "20261220")
    r = conn.execute("SELECT revenue, net_profit, total_assets FROM financial_reports WHERE stock_id=1").fetchone()
    assert r == (100.0, 50.0, 900.0)  # 新值为空保留原值
    assert conn.execute("SELECT roe, interest_coverage_ratio FROM financial_indicators WHERE stock_id=1").fetchone() == (20.0, 6.25)
    with pytest.raises(SystemExit):
        fs.apply(conn, rows, "20261220")
    fs.restore(conn, "20261220")
    assert _dump(conn) == before


def test_apply_rolls_back_on_error(conn, rows):
    before = _dump(conn)
    rows["indicators"][0]["nope"] = 1
    with pytest.raises(sqlite3.OperationalError):
        fs.apply(conn, rows, "20261220")
    assert _dump(conn) == before
    assert not conn.execute("SELECT 1 FROM sqlite_master WHERE name LIKE '%finsync%'").fetchone()


def test_risk_uses_asset_liability_ratio_percent():
    from services.factor_engine import FactorEngine

    e = FactorEngine.__new__(FactorEngine)
    m = {"current_ratio": 2.5, "interest_coverage_ratio": 8, "debt_to_equity": 35.0}
    assert e._calc_risk(m, {})[1] == 100
    assert e._calc_risk({**m, "debt_to_equity": 85.0}, {})[1] < 60


def test_weekly_job_runs_fin_sync_before_v5():
    src = open("scripts/run_scheduled_job.py", encoding="utf-8").read()
    assert 0 < src.index('("fin_sync.py", "fin_sync", ["--weekly"])') < src.index("r = sync_v5_weekly(log=log)")


def test_refresh_keeps_old_file_when_download_is_short(tmp_path, monkeypatch):
    """下载明显变少的期不替换原文件并报出来;刚结束、还没人披露的期不算错。"""
    import sys
    import types

    sys.path.insert(0, "scripts")
    import arctic_import_fin as imp
    import fin_sync as cli
    import stage3_download as d3

    for n in d3.FIN_EXTRA:
        d3.write_parquet(pd.DataFrame({"a": range(100)}), tmp_path / "fin" / n / "20260930.parquet")
    size = {"income": 50, "balancesheet": 100, "cashflow": 120, "fina_indicator": 95}
    fns = {f"{n}_vip": types.SimpleNamespace(__name__=n) for n in size}
    monkeypatch.setattr("services.tushare_adapter._pro", lambda: types.SimpleNamespace(**fns))
    monkeypatch.setattr(imp, "DEFAULT_STAGING", tmp_path)
    monkeypatch.setattr(d3, "call", lambda fn, respect, **k: pd.DataFrame({"a": [1]}))
    monkeypatch.setattr(d3, "fetch_all", lambda fn, respect, period=None, **k: pd.DataFrame(
        {"a": range(size[fn.__name__] if period == "20260930" else 0)}))
    monkeypatch.setattr("services.arctic_store.get_library", lambda *a, **k: None)
    seen = []
    monkeypatch.setattr(imp, "import_statement", lambda name, *a, **k: (seen.append((name, k["start"], k["end"])) or {"rows_after": 1}, None))
    r = cli.refresh(["20260930", "20261231"])
    assert r["short"] == ["income/20260930:50/100"]
    rows = {n: len(pd.read_parquet(tmp_path / "fin" / n / "20260930.parquet")) for n in size}
    assert rows == {"income": 100, "balancesheet": 100, "cashflow": 120, "fina_indicator": 95}
    assert not (tmp_path / "fin" / "income" / "20261231.parquet").exists()
    assert [x[0] for x in seen] == list(imp.ORDER) and seen[0][1:] == ("20260930", "20261231")
