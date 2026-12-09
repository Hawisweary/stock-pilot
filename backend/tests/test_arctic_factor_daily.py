"""每日续算技术因子(scripts/arctic_factor_daily.py)。不联网,临时 LMDB。"""
from __future__ import annotations

import os
import sys

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

pytest.importorskip("arcticdb")

import scripts.arctic_factor_backfill as fb  # noqa: E402
import scripts.arctic_factor_daily as fd  # noqa: E402
from services import arctic_store as st  # noqa: E402
from services import factor_panel as fp  # noqa: E402

DAYS = pd.bdate_range("2024-01-01", periods=400)
CODES = ["000001.SZ", "600519.SH", "300750.SZ", "688001.SH"]


def _rows(days):
    rng = np.random.default_rng(7)
    daily, adj, basic = [], [], []
    for j, c in enumerate(CODES):
        px = 10 * (j + 1) * np.exp(np.cumsum(rng.normal(0, 0.02, len(DAYS))))
        f = np.where(np.arange(len(DAYS)) >= 395, 1.5, 1.0) if j == 0 else np.ones(len(DAYS))  # 000001 新的几天里除权
        raw = px / f
        start = 300 if c == "688001.SH" else 0                                                # 688001 上市不久
        for i, d in enumerate(DAYS):
            if d not in days or i < start:
                continue
            td = d.strftime("%Y%m%d")
            daily.append({"ts_code": c, "trade_date": td, "open": raw[i], "high": raw[i] * 1.01, "low": raw[i] * 0.99,
                          "close": raw[i], "pre_close": raw[i], "change": 0.0, "pct_chg": 0.0,
                          "vol": float(rng.integers(100, 1000)), "amount": 1.0})
            adj.append({"ts_code": c, "trade_date": td, "adj_factor": f[i]})
            basic.append({"ts_code": c, "trade_date": td, "turnover_rate": float(rng.uniform(0.5, 3))})
    return daily, adj, basic


def _write(lib, days):
    daily, adj, basic = _rows(days)
    for name, conv, rows in ((st.DAILY, st.from_tushare_daily, daily), (st.ADJ, st.from_tushare_adj, adj),
                             (st.BASIC, st.from_tushare_basic, basic)):
        st.write_days(name, conv(pd.DataFrame(rows)), lib)


def test_daily_update_matches_full_backfill(tmp_path):
    uri = f"lmdb://{tmp_path / 'arctic'}?map_size=1GB"
    lib = st.get_library(st.LIB_CN, uri=uri)
    assert fd.update(lib, uri=uri)["skipped"].startswith("没有")       # 回算前:跳过
    _write(lib, set(DAYS[:390]))
    panel, _ = fb.build(lib)
    fb.write(panel, lib, uri=uri)
    _write(lib, set(DAYS[390:]))                                         # 双写又进来 10 天

    dry = fd.update(lib, uri=uri, dry_run=True)
    assert dry["appended_days"] == 0 and len(dry["days"]) == 10
    r = fd.update(lib, uri=uri)
    assert r["appended_days"] == 10 and r["rows"] == 40 and r["daily_last"] == str(DAYS[-1].date())
    assert fd.update(lib, uri=uri)["appended_days"] == 0                 # 再跑不重复
    assert lib.read_metadata(fb.FACTOR_TECH).metadata["version"] == fb.META["version"]   # 追加后版本标记还在

    got = lib.read(fb.FACTOR_TECH).data
    full, _ = fb.build(lib)                                              # 整表重算作对照
    assert got.index.is_monotonic_increasing and len(got) == len(full)
    new = got[got.index.get_level_values(0) >= DAYS[390]]
    ref = full[full.index.get_level_values(0) >= DAYS[390]]
    pd.testing.assert_frame_equal(new[fp.FACTOR_IDS], ref[fp.FACTOR_IDS], rtol=1e-6)
    old = got[got.index.get_level_values(0) < DAYS[390]]
    ref_old = full[full.index.get_level_values(0) < DAYS[390]]
    pd.testing.assert_frame_equal(old[fp.FACTOR_IDS], ref_old[fp.FACTOR_IDS], rtol=1e-6)   # 以前的值不受新除权影响


def test_main_skips_without_lmdb_dir(tmp_path, capsys):
    assert fd.main(["--uri", f"lmdb://{tmp_path / 'nope'}"]) == 0
    assert "没有 ArcticDB 库目录" in capsys.readouterr().out


def test_scheduler_summary(monkeypatch):
    import json
    import subprocess
    import types

    from services import scheduler

    def fake(out, rc=0):
        monkeypatch.setattr(subprocess, "run", lambda *a, **k: types.SimpleNamespace(
            returncode=rc, stdout="日志\n" + json.dumps(out, ensure_ascii=False), stderr="boom"))

    fake({"daily_last": "2026-12-07", "appended_days": 1})
    assert scheduler._arctic_factor_daily() == "至2026-12-07,追加1天"
    fake({"skipped": "没有 factor_tech(回算还没跑)"})
    assert scheduler._arctic_factor_daily().startswith("跳过:没有 factor_tech")
    fake({}, rc=1)
    with pytest.raises(RuntimeError):
        scheduler._arctic_factor_daily()


def test_factor_tech_reader_and_ic_switch(tmp_path, monkeypatch):
    import sqlite3

    from services import factor_tech as ft
    from services import ic_engine as ie

    uri = f"lmdb://{tmp_path / 'arctic'}?map_size=1GB"
    lib = st.get_library(st.LIB_CN, uri=uri)
    days = pd.bdate_range("2026-01-01", periods=30)
    idx = pd.MultiIndex.from_product([days, ["000001.SZ", "830001.BJ"]], names=["trade_date", "ts_code"])
    df = pd.DataFrame({c: np.arange(len(idx), dtype="float64") for c in fp.FACTOR_IDS}, index=idx)
    df.loc[(days[3], "000001.SZ"), "F009"] = np.nan
    lib.write(ft.FACTOR_TECH, df)
    db = str(tmp_path / "afr.db")
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE stocks (id INTEGER PRIMARY KEY, code TEXT)")
    c.execute("INSERT INTO stocks VALUES (5, '000001')")                    # 830001 不在股票表 → 不出
    c.commit()
    c.close()
    rows = ft.factor_rows("F009", days=10, lib=lib, db_path=db)
    assert len(rows) == 10 and rows[0]["date"] == days[-10].strftime("%Y-%m-%d")
    assert rows[-1] == {"stock_id": 5, "code": "000001", "date": days[-1].strftime("%Y-%m-%d"),
                        "value": float(df.loc[(days[-1], "000001.SZ"), "F009"])}
    assert len(ft.factor_rows("F009", days=30, lib=lib, db_path=db)) == 29   # 空值去掉

    monkeypatch.setattr(ft, "factor_rows", lambda fid, **k: ["arctic", fid])
    monkeypatch.setenv("AFR_FACTOR_ENGINE", "arctic")
    assert ie._load_factor_rows("F011") == ["arctic", "F011"]
    monkeypatch.setattr(ie, "DB_PATH", db)
    sqlite3.connect(db).executescript("CREATE TABLE factor_values (stock_id INTEGER, date TEXT, factor_id TEXT, value REAL);")
    assert ie._load_factor_rows("F001") == []                               # 非技术因子照旧读 SQLite
    monkeypatch.setenv("AFR_FACTOR_ENGINE", "sqlite")
    assert ie._load_factor_rows("F011") == []
