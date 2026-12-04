"""P2 技术因子回算 → ArcticDB(scripts/arctic_factor_backfill.py)。不联网,临时 LMDB / 临时 SQLite。"""
from __future__ import annotations

import os
import sqlite3
import sys

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

pytest.importorskip("arcticdb")

import scripts.arctic_factor_backfill as fb  # noqa: E402
from services import arctic_store as st  # noqa: E402
from services import factor_panel as fp  # noqa: E402

DAYS = pd.bdate_range("2025-01-01", periods=80)
CODES = ["000001.SZ", "600519.SH", "300750.SZ"]


@pytest.fixture
def env(tmp_path):
    uri = f"lmdb://{tmp_path / 'arctic'}?map_size=1GB"
    lib = st.get_library(st.LIB_CN, uri=uri)
    rng = np.random.default_rng(3)
    daily, adj, basic = [], [], []
    for j, c in enumerate(CODES):
        px = 10 * (j + 1) * np.exp(np.cumsum(rng.normal(0, 0.02, len(DAYS))))
        f = np.where(np.arange(len(DAYS)) >= 50, 2.0, 1.0) if j == 0 else np.ones(len(DAYS))  # 000001 第 50 天 2:1 拆股
        raw = px / f
        for i, d in enumerate(DAYS):
            td = d.strftime("%Y%m%d")
            daily.append({"ts_code": c, "trade_date": td, "open": raw[i], "high": raw[i] * 1.01, "low": raw[i] * 0.99,
                          "close": raw[i], "pre_close": raw[i], "change": 0.0, "pct_chg": 0.0,
                          "vol": float(rng.integers(100, 1000)), "amount": 1.0})
            adj.append({"ts_code": c, "trade_date": td, "adj_factor": f[i]})
            basic.append({"ts_code": c, "trade_date": td, "turnover_rate": float(rng.uniform(0.5, 3))})
    for name, conv, rows in ((st.DAILY, st.from_tushare_daily, daily), (st.ADJ, st.from_tushare_adj, adj),
                             (st.BASIC, st.from_tushare_basic, basic)):
        st.write_days(name, conv(pd.DataFrame(rows)), lib)
    return uri, lib


def test_backfill_chunked_equals_single_and_check(env, capsys):
    uri, lib = env
    one, info1 = fb.build(lib, chunk=10)
    _, info2 = fb.build(lib, chunk=1, stage_to=None)
    assert info1["rows"] == info2["rows"] == 80 * 3 and info1["stocks"] == 3
    rc = fb.main(["--uri", uri, "--snapshot", "s1"])
    assert rc == 0
    import arcticdb as adb

    l2 = adb.Arctic(uri)[st.LIB_CN]
    got = l2.read(fb.FACTOR_TECH).data
    assert got.index.is_monotonic_increasing
    pd.testing.assert_frame_equal(got, one)                             # 分批写入 = 一次算完
    assert (l2.read_metadata(fb.FACTOR_TECH).metadata or {}).get("version") == "v2"
    assert "s1" in l2.list_snapshots()
    assert fb.main(["--uri", uri, "--check"]) == 0
    # 拆股前后动量连续(用的是前复权价):第 50 天的 1 日收益不该是 -50%
    s = got.xs("000001.SZ", level="ts_code")["F009"]
    assert s.notna().any() and s.abs().max() < 60


def test_snapshot_and_compare_sqlite(env, tmp_path, capsys):
    uri, lib = env
    db = str(tmp_path / "afr.db")
    conn = sqlite3.connect(db)
    conn.executescript("""CREATE TABLE stocks (id INTEGER PRIMARY KEY, code TEXT);
                          CREATE TABLE factor_values (stock_id INTEGER, date TEXT, factor_id TEXT, value REAL, rank INTEGER);""")
    conn.executemany("INSERT INTO stocks VALUES (?,?)", [(1, "000001"), (2, "600519"), (3, "300750")])
    fb.main(["--uri", uri])
    new = lib.read(fb.FACTOR_TECH).data
    rows = []
    for (d, c), r in new.dropna(subset=["F009"]).iterrows():
        sid = {"000001.SZ": 1, "600519.SH": 2, "300750.SZ": 3}[c]
        rows.append((sid, d.strftime("%Y-%m-%d"), "F009", round(r["F009"], 2), None))
    conn.executemany("INSERT INTO factor_values VALUES (?,?,?,?,?)", rows)
    conn.commit()
    conn.close()
    assert fb.main(["--uri", uri, "--snapshot-sqlite", "old_fv", "--sqlite", db]) == 0
    snap = lib.read("old_fv").data
    assert len(snap) == len(rows) and set(snap["factor_id"]) == {"F009"}
    r = fb.compare_sqlite(lib, db)
    assert r["factors"]["F009"]["same"] == 1.0 and r["factors"]["F009"]["both"] == len(rows)   # 2 位小数口径相同
