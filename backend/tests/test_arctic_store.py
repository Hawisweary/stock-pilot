"""D7 ArcticDB 数据访问层 + 原始数据导入 + SQLite 对账。不联网,临时 LMDB / 临时 SQLite。"""
from __future__ import annotations

import fcntl
import os
import sqlite3
import sys

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

pytest.importorskip("arcticdb")

import scripts.arctic_import_staging as imp  # noqa: E402
from services import arctic_store as st  # noqa: E402
from services.timeseries_store import ArcticStore, SQLiteStore  # noqa: E402


@pytest.fixture
def uri(tmp_path):
    return f"lmdb://{tmp_path / 'arctic'}?map_size=1GB"


@pytest.fixture
def lib(uri):
    return st.get_library(uri=uri)


def ts_daily(day: str, rows: dict[str, float]) -> pd.DataFrame:
    """Tushare daily 原始格式:vol 手、amount 千元。"""
    return pd.DataFrame({
        "ts_code": list(rows), "trade_date": day,
        "open": list(rows.values()), "high": list(rows.values()), "low": list(rows.values()),
        "close": list(rows.values()), "pre_close": list(rows.values()), "change": 0.0, "pct_chg": 1.2345,
        "vol": 12.34, "amount": 5.678,
    })


def test_from_tushare_daily_units_and_index():
    df = st.from_tushare_daily(pd.concat([ts_daily("20261026", {"600519.SH": 1500.0, "000001.SZ": 11.3}),
                                          ts_daily("20261026", {"000001.SZ": 11.3})]))  # 重复行去重
    assert list(df.index.names) == ["trade_date", "ts_code"] and len(df) == 2
    r = df.loc[(pd.Timestamp("2026-10-26"), "000001.SZ")]
    assert r["volume"] == pytest.approx(1234.0) and r["amount"] == pytest.approx(5678.0)  # 手→股、千元→元
    assert r["change_pct"] == 1.2345 and "vol" not in df.columns and "pct_chg" not in df.columns
    assert df.index.is_monotonic_increasing


def test_to_ts_codes():
    assert st.to_ts_codes(["600519", "000001", "300750", "688981", "920022", "830799", "000001.sz"]) == [
        "600519.SH", "000001.SZ", "300750.SZ", "688981.SH", "920022.BJ", "830799.BJ", "000001.SZ"]


def test_write_days_append_replace_and_gap_fill(lib):
    d = lambda day, px: st.from_tushare_daily(ts_daily(day, {"A.SZ": px, "B.SZ": px}))  # noqa: E731
    assert st.write_days("daily", pd.concat([d("20260105", 1), d("20260107", 3)]), lib)["appended_days"] == 2
    r = st.write_days("daily", pd.concat([d("20260106", 2), d("20260107", 30), d("20260108", 4)]), lib)
    assert r == {"appended_days": 1, "replaced_days": 2}  # 06 补缺、07 整天替换、08 追加
    out = st.read_panel("daily", lib=lib, columns=["close"])
    assert len(out) == 8 and not out.index.duplicated().any()
    assert out["close"].xs("A.SZ", level=1).tolist() == [1, 2, 30, 4]
    assert st.last_date("daily", lib) == pd.Timestamp("2026-01-08")
    with pytest.raises(ValueError):
        st.write_days("daily", out.reset_index().set_index("trade_date"), lib)


def test_read_daily_codes_and_adjust(lib):
    daily = pd.concat([ts_daily("20260105", {"600519.SH": 10.0, "000001.SZ": 5.0}),
                       ts_daily("20260106", {"600519.SH": 5.0, "000001.SZ": 5.0})])  # 600519 6 日 1 拆 2
    adj = pd.DataFrame({"ts_code": ["600519.SH", "000001.SZ"] * 2, "trade_date": ["20260105"] * 2 + ["20260106"] * 2,
                        "adj_factor": [1.0, 3.0, 2.0, 3.0]})
    st.write_days("daily", st.from_tushare_daily(daily), lib)
    st.write_days("adj_factor", st.from_tushare_adj(adj), lib)
    raw = st.read_daily(codes=["600519"], lib=lib)
    assert raw.index.get_level_values(1).unique().tolist() == ["600519.SH"]
    assert raw["close"].tolist() == [10.0, 5.0]
    assert st.read_daily(codes=["600519"], adjust="qfq", lib=lib)["close"].tolist() == [5.0, 5.0]
    assert st.read_daily(codes=["600519"], adjust="hfq", lib=lib)["close"].tolist() == [10.0, 10.0]
    assert st.read_daily(start="2026-01-06", lib=lib).index.get_level_values(0).unique().tolist() == [
        pd.Timestamp("2026-01-06")]


def test_writer_lock_is_exclusive(uri):
    with st.writer_lock("daily", uri=uri):
        lock = os.path.join(uri[len("lmdb://"):].split("?")[0], ".locks", "cn_market.daily.lock")
        fd = os.open(lock, os.O_RDWR)
        try:
            with pytest.raises(BlockingIOError):
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        finally:
            os.close(fd)
    with st.writer_lock("daily", uri=uri, blocking=False):  # 释放后可再拿
        pass


def test_snapshot_keeps_old_data(lib):
    st.write_days("daily", st.from_tushare_daily(ts_daily("20260105", {"A.SZ": 1.0})), lib)
    st.snapshot("before", lib)
    st.write_days("daily", st.from_tushare_daily(ts_daily("20260105", {"A.SZ": 9.0})), lib)
    assert st.read_panel("daily", lib=lib)["close"].tolist() == [9.0]
    assert st.read_panel("daily", lib=lib, as_of="before")["close"].tolist() == [1.0]


# ── 导入 / 盘点 / 对账 ─────────────────────────────────────────────────


def _staging(tmp_path, days=("20260105", "20260106", "20260107")):
    root = tmp_path / "staging"
    for name in imp.SETS:
        (root / name).mkdir(parents=True)
    pd.DataFrame({"cal_date": list(days), "is_open": 1}).to_parquet(root / "trade_cal.parquet")
    for i, day in enumerate(days):
        px = {"600519.SH": 10.0 + i, "000001.SZ": 5.0 + i, "920022.BJ": 2.0}
        ts_daily(day, px).to_parquet(root / "daily" / f"{day}.parquet")
        pd.DataFrame({"ts_code": list(px), "trade_date": day,
                      "adj_factor": [1.0 if i < 2 else 2.0, 1.0, 1.0]}).to_parquet(root / "adj_factor" / f"{day}.parquet")
        pd.DataFrame({"ts_code": list(px), "trade_date": day, "close": list(px.values()),
                      "turnover_rate": 1.2345, "pe": 10.0}).to_parquet(root / "daily_basic" / f"{day}.parquet")
    return root


def test_import_resume_and_check(tmp_path, lib, uri, capsys):
    root = _staging(tmp_path)
    r = imp.import_set("daily", root, lib, chunk_days=2, uri=uri)
    assert r["written_days"] == 3 and r["rows"] == 9
    assert imp.import_set("daily", root, lib, uri=uri)["written_days"] == 0  # 续传:全部跳过
    for name in ("adj_factor", "daily_basic"):
        imp.import_set(name, root, lib, uri=uri)
    assert "close" not in st.read_panel("daily_basic", lib=lib).columns
    assert imp.check(root, lib) == 0
    ts_daily("20260108", {"600519.SH": 1.0}).to_parquet(root / "daily" / "20260108.parquet")
    assert imp.check(root, lib) == 1  # 原始文件多出一天未导入
    assert "未导入 1" in capsys.readouterr().out


def _sqlite(tmp_path, rows):
    path = str(tmp_path / "afr.db")
    conn = sqlite3.connect(path)
    conn.executescript("""
        CREATE TABLE stocks (id INTEGER PRIMARY KEY, code TEXT, name TEXT);
        CREATE TABLE stock_daily_quotes (id INTEGER PRIMARY KEY, stock_id INT, trade_date TEXT, open REAL, high REAL,
            low REAL, close REAL, volume REAL, amount REAL, change_pct REAL, turnover REAL);
        INSERT INTO stocks VALUES (1, '600519', '贵州茅台'), (2, '000001', '平安银行'), (3, '000002', '万科A');
    """)
    conn.executemany("INSERT INTO stock_daily_quotes (stock_id, trade_date, open, high, low, close, volume, amount,"
                     " change_pct, turnover) VALUES (?,?,?,?,?,?,?,?,?,?)", rows)
    conn.commit()
    conn.close()
    return path


def test_reconcile_classifies_known_sqlite_issues(tmp_path, lib, uri):
    root = _staging(tmp_path)
    for name in imp.SETS:
        imp.import_set(name, root, lib, uri=uri)
    ok = lambda sid, day, px: (sid, day, px, px, px, px, 1234.0, 5678.0, 1.2345, 1.2345)  # noqa: E731
    rows = [
        ok(1, "2026-01-07", 12.0), ok(2, "2026-01-07", 7.0),
        (1, "2026-01-05", 5.0, 5.0, 5.0, 5.0, 1234.0, 5678.0, 1.23, 1.23),  # 被改写成前复权价(因子 1→2)、2 位小数
        (2, "2026-01-05", 5.0, 5.0, 5.0, 5.0, 12.0, 5678.0, 1.2345, 1.2345),  # 成交量存的是手
        (2, "2026-01-06", 6.0, 6.0, 6.0, 6.5, 1234.0, 5678.0, 1.2345, 1.2345),  # 真不符
        (3, "2026-01-06", 1.0, 1.0, 1.0, 1.0, 0.0, 0.0, 0.0, 0.0),  # ArcticDB 没有(停牌占位)
    ]
    r = imp.reconcile(_sqlite(tmp_path, rows), lib)
    assert r["both"] == 5 and r["sqlite_only"] == 1 and r["sqlite_only_zero_vol"] == 1
    assert r["arctic_only"] == 4 and r["arctic_only_unknown_stock"] == 3  # 600519 06 日 + 920022 三天
    kinds = r["col_mismatch_by_kind"]
    assert kinds["close"] == {"qfq": 1, "other": 1} and kinds["volume"] == {"unit_x100": 1}
    assert kinds["change_pct"] == {"rounded": 1} and r["unexplained"]["close"] == 1
    assert r["examples_unexplained"]["close"] == [["20260106", "000001.SZ", 6.5, 6.0]]


def test_arctic_store_matches_sqlite_store(tmp_path, lib, uri):
    root = _staging(tmp_path)
    imp.import_set("daily", root, lib, uri=uri)
    rows = [(1, f"2026-01-0{5 + i}", 10.0 + i, 10.0 + i, 10.0 + i, 10.0 + i, 1234.0, 5678.0, 1.2345, 1.2345)
            for i in range(3)]
    db = _sqlite(tmp_path, rows)
    sq, ar = SQLiteStore(db), ArcticStore(uri=uri, db_path=db)
    for kw in ({"codes": ["600519"]}, {"stock_id": 1, "start": "2026-01-06"}, {"codes": ["600519"], "limit": 2}):
        assert ar.read_bars(**kw) == sq.read_bars(**kw)
    assert ar.read_bars(stock_id=99) == []
    assert all(r["code"] != "920022" for r in ar.read_bars())  # stocks 表里没有的不返回


def test_classify_mismatch_nan():
    c = imp.classify_mismatch("close", np.array([np.nan, 1.0]), np.array([1.0, np.nan]))
    assert c.tolist() == ["sqlite_null", "arctic_null"]
