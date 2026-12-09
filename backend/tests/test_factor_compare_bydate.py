"""factor_compare_bydate:按日对比找出被覆盖的日子;合成因子撞号检查。"""
import os
import sqlite3
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scripts.factor_compare_bydate import compare_by_date, merge_registry


def test_overwritten_days_are_found_and_excluded():
    dates = pd.bdate_range("2026-08-03", periods=6)
    codes = [f"{i:06d}.SZ" for i in range(200)]
    idx = pd.MultiIndex.from_product([dates, codes], names=["trade_date", "ts_code"])
    rng = np.random.default_rng(1)
    new = pd.DataFrame({"F016": rng.normal(0, 30, len(idx))}, index=idx)
    old = new.round(2)
    for d in (dates[1], dates[4]):  # 这两天被合成因子覆盖
        old.loc[d, "F016"] = rng.uniform(0, 25, len(codes))
    r = compare_by_date(old, new, ["F016"])["factors"]["F016"]
    assert r["bad_days"] == 2
    assert r["bad_recent"] == [str(dates[1])[:10], str(dates[4])[:10]]
    assert r["corr_all"] < 0.9
    assert r["corr_without_bad"] > 0.999


def test_merge_registry_reports_only_colliding_ids():
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE factor_registry (factor_id TEXT, name TEXT, category TEXT, formula TEXT)")
    conn.executemany(
        "INSERT INTO factor_registry VALUES (?,?,?,?)",
        [("F016", "tech_multi_equal", "合成", ""), ("F099", "tech_multi_ic_ir", "合成", ""),
         ("F014", "turnover_adj", "流动性", "")],
    )
    assert merge_registry(conn) == [["F016", "tech_multi_equal"]]
