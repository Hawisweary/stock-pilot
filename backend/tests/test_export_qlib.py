"""ArcticDB → qlib 数据目录(scripts/export_qlib.py)。不联网,临时 LMDB / 临时目录。"""
from __future__ import annotations

import os
import sys

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

pytest.importorskip("arcticdb")

import scripts.export_qlib as eq  # noqa: E402
from services import arctic_store as st  # noqa: E402
from services import cn_reference as ref  # noqa: E402

DAYS = pd.bdate_range("2026-09-01", periods=12)


def test_export_layout_values_and_flags(tmp_path):
    uri = f"lmdb://{tmp_path / 'arctic'}?map_size=1GB"
    lib = st.get_library(st.LIB_CN, uri=uri)
    daily, adj = [], []
    for i, d in enumerate(DAYS):
        td = d.strftime("%Y%m%d")
        # 600519:第 8 天 10 送 10(原始价减半、因子翻倍);第 6 天涨停
        f = 2.0 if i >= 7 else 1.0
        px = [100, 101, 102, 103, 104, 114.4, 115, 57.5, 58, 58, 58, 59][i]
        pre = [None, 100, 101, 102, 103, 104, 114.4, 57.5, 57.5, 58, 58, 58][i]
        daily.append({"ts_code": "600519.SH", "trade_date": td, "open": px, "high": px, "low": px, "close": px,
                      "pre_close": pre, "change": 0.0, "pct_chg": 1.0, "vol": 100.0, "amount": px * 10000.0})
        adj.append({"ts_code": "600519.SH", "trade_date": td, "adj_factor": f})
        if i not in (3, 4):                                             # 300750 第 4、5 天停牌
            daily.append({"ts_code": "300750.SZ", "trade_date": td, "open": 10, "high": 10, "low": 10, "close": 10,
                          "pre_close": 10, "change": 0.0, "pct_chg": 0.0, "vol": 50.0, "amount": 50000.0})
            adj.append({"ts_code": "300750.SZ", "trade_date": td, "adj_factor": 3.0})
    st.write_days(st.DAILY, st.from_tushare_daily(pd.DataFrame(daily)), lib)
    st.write_days(st.ADJ, st.from_tushare_adj(pd.DataFrame(adj)), lib)

    out = tmp_path / "qlib" / "cn"
    meta = eq.export(str(out), lib=lib)
    assert meta["days"] == 12 and meta["instruments"] == 2
    assert (out / "calendars" / "day.txt").read_text().split()[0] == "2026-09-01"
    inst = (out / "instruments" / "all.txt").read_text().strip().splitlines()
    assert sorted(inst) == ["SH600519\t2026-09-01\t2026-09-16", "SZ300750\t2026-09-01\t2026-09-16"]

    def read(code, field):
        a = np.fromfile(out / "features" / code / f"{field}.day.bin", dtype="<f4")
        return int(a[0]), a[1:]

    i0, close = read("sh600519", "close")
    assert i0 == 0 and len(close) == 12
    assert close[7] == pytest.approx(115.0) and close[6] == pytest.approx(115.0)    # 复权价:除权日连续
    _, factor = read("sh600519", "factor")
    assert factor[0] == 1.0 and factor[-1] == 2.0
    _, vol = read("sh600519", "volume")
    assert vol[0] == pytest.approx(10000.0) and vol[-1] == pytest.approx(5000.0)    # 股数 / factor
    _, up = read("sh600519", "limit_up")
    assert up[5] == 1.0 and up.sum() == 1                                          # 114.4 = 104 × 1.1
    _, up_o = read("sh600519", "limit_up_open")
    assert up_o[5] == 1.0 and up_o.sum() == 1                                      # 这份假数据里开盘价 = 收盘价
    _, c2 = read("sz300750", "close")
    assert np.isnan(c2[3]) and np.isnan(c2[4]) and c2[5] == pytest.approx(10.0)    # 停牌日 NaN,不填前值
    assert not (tmp_path / "qlib" / "cn.tmp").exists()


def test_limit_pct_rules():
    codes = pd.Series(["600000.SH", "300750.SZ", "300750.SZ", "688001.SH", "830001.BJ", "000001.SZ"])
    dates = pd.Series(pd.to_datetime(["2026-01-05", "2020-08-21", "2020-08-24", "2026-01-05", "2026-01-05", "2026-01-05"]))
    st_ = pd.Series([False, False, False, False, False, True])
    assert eq.limit_pct(codes, dates, st_).tolist() == [0.10, 0.10, 0.20, 0.20, 0.30, 0.05]
    late = pd.Series(pd.to_datetime(["2026-07-06"]), index=[5])                    # 这天起主板 ST 也是 10%
    assert eq.limit_pct(codes[5:], late, st_[5:]).tolist() == [0.10]


def test_st_names_fall_back_to_staging(tmp_path):
    """开发机的 ArcticDB 没有 namechange,历史名称从下载目录读;两处都没有时如实写 none。"""
    lib = st.get_library(st.LIB_CN, uri=f"lmdb://{tmp_path / 'arctic'}?map_size=1GB")
    assert ref.load_names(lib)[1] == "none"
    (tmp_path / "staging" / "namechange").mkdir(parents=True)
    pd.DataFrame([{"ts_code": "600001.SH", "name": "ST测试", "start_date": "20260903", "end_date": "20260908",
                   "ann_date": "20260902", "change_reason": "ST"}]).to_parquet(
        tmp_path / "staging" / "namechange" / "a.parquet")
    names, src = ref.load_names(lib, str(tmp_path / "staging"))
    assert src == "staging"
    df = pd.DataFrame({"ts_code": ["600001.SH"] * 3, "trade_date": pd.to_datetime(["2026-09-02", "2026-09-03", "2026-09-09"])})
    assert eq.st_mask(df, names).tolist() == [False, True, False]


def test_fin_fields_switch_on_announcement_day(tmp_path, monkeypatch):
    from services import expr_check
    from services import fin_factors as ff

    lib = st.get_library(st.LIB_CN, uri=f"lmdb://{tmp_path / 'arctic'}?map_size=1GB")
    tds = [d.strftime("%Y%m%d") for d in DAYS]
    st.write_days(st.DAILY, st.from_tushare_daily(pd.DataFrame([{"ts_code": "600519.SH", "trade_date": t, "open": 10, "high": 10, "low": 10, "close": 10, "pre_close": 10,
                                                                "change": 0.0, "pct_chg": 0.0, "vol": 100.0, "amount": 1000.0} for t in tds])), lib)
    st.write_days(st.ADJ, st.from_tushare_adj(pd.DataFrame([{"ts_code": "600519.SH", "trade_date": t, "adj_factor": 1.0} for t in tds])), lib)
    cols = dict.fromkeys(("n_income", "n_income_attr_p", "revenue", "oper_cost", "n_cashflow_act", "total_hldr_eqy_exc_min_int"), 1.0)
    v = pd.DataFrame([{**cols, "ts_code": "600519.SH", "comp_type": "1", "total_assets": 100.0, "total_liab": liab, "end_date": pd.Timestamp(e), "known_date": pd.Timestamp(k)}
                      for e, k, liab in (("2026-03-31", "2026-04-20", 30.0), ("2026-06-30", "2026-09-05", 50.0))])      # 9 月 5 日是周六
    monkeypatch.setattr(ff, "load_versions", lambda *a, **k: v)
    meta = eq.export(str(tmp_path / "q"), lib=lib, fin=True)
    assert set(ff.QLIB_FIELDS) <= set(meta["fields"])
    lev = np.fromfile(tmp_path / "q" / "features" / "sh600519" / "fin_lev.day.bin", dtype="<f4")[1:]
    assert lev[:4] == pytest.approx([-0.3] * 4) and lev[4:] == pytest.approx([-0.5] * 8)                              # 下一个交易日(周一)起生效
    assert expr_check.check("Rank($fin_lev, 20)", ff.QLIB_FIELDS).ok and not expr_check.check("Rank($fin_lev, 20)").ok
