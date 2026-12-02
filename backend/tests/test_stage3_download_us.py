"""阶段 3 美股:成分区间、与 Wikipedia 对账、Tiingo 补数计划(代码复用判断)。不联网。"""
from __future__ import annotations

import os
import sys

import pandas as pd

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import scripts.stage3_download_us as us  # noqa: E402


def _comp(rows):
    return pd.DataFrame({"date": [d for d, _ in rows], "tickers": [",".join(t) for _, t in rows]})


def test_build_members_intervals_and_reentry():
    comp = _comp([
        ("2015-06-01", ["A", "B", "OLD"]),
        ("2016-03-01", ["A", "B", "C"]),        # OLD 调出(最后在册 2015-06-01),C 加入
        ("2017-01-02", ["A", "C"]),             # B 调出,最后在册 2016-03-01
        ("2018-01-02", ["A", "B", "C"]),        # B 重新加入
    ])
    m = us.build_members(comp)
    rows = {(r.ticker, r.start, r.end) for r in m.itertuples()}
    assert ("A", "2015-06-01", None) in rows
    assert ("B", "2015-06-01", "2016-03-01") in rows and ("B", "2018-01-02", None) in rows
    assert ("C", "2016-03-01", None) in rows
    assert not any(t == "OLD" for t, _, _ in rows)  # 2016 年前就调出的不要


def test_reconcile_diff():
    m = pd.DataFrame({"ticker": ["A", "B", "X"], "start": "2016-01-01", "end": [None, None, "2017-01-01"]})
    wiki = pd.DataFrame({"Symbol": ["A", "NEW"]})
    r = us.reconcile(m, wiki, "2026-08-18")
    assert r["in_wiki_not_fja"] == ["NEW"] and r["in_fja_not_wiki"] == ["B"]


def test_plan_tiingo_overlap_recycled_and_missing():
    members = pd.DataFrame({
        "ticker": ["DEAD", "REUSE", "GONE", "BRK.B"],
        "start": ["2016-01-01", "2016-01-01", "2016-01-01", "2016-01-01"],
        "end": ["2019-05-01", "2018-01-01", "2020-01-01", "2019-01-01"],
    })
    tt = pd.DataFrame({
        "ticker": ["dead", "REUSE", "BRK-B"],
        "assetType": "Stock",
        "startDate": ["2000-01-03", "2021-06-01", "1996-05-09"],   # REUSE 的记录在调出之后才开始 → 代码被复用
        "endDate": ["2019-05-10", "2026-11-30", "2026-11-30"],
    })
    p = us.plan_tiingo(members, ["DEAD", "REUSE", "GONE", "BRK-B"], tt)
    assert [x["ticker"] for x in p["fetch"]] == ["BRK-B", "DEAD"]
    assert [x["ticker"] for x in p["recycled"]] == ["REUSE"]
    assert p["no_record"] == ["GONE"]


def test_yf_symbol():
    assert us.yf_symbol("brk.b") == "BRK-B" and us.yf_symbol("AAPL") == "AAPL"
