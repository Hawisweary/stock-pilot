"""质押统计 / 股东户数 / 筹码改按日期拉全市场(2026-12-05)。不联网(假 Tushare),临时 SQLite。"""
from __future__ import annotations

import os
import sqlite3
import sys

import pandas as pd
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from services import trade_calendar as tc  # noqa: E402
from services import tushare_adapter as ta  # noqa: E402
from services import tushare_event_sync as tes  # noqa: E402

OPEN = {"2026-11-23", "2026-11-24", "2026-11-25", "2026-11-26", "2026-11-27",
        "2026-11-30", "2026-12-01", "2026-12-02", "2026-12-03"}          # 12-04 当作休市:那周最后一天是 12-03


class FakePro:
    """每次最多返回 page 行,按 offset 翻页。"""

    def __init__(self, page=3):
        self.page, self.calls = page, []

    def _rows(self, api, kw):
        if api == "pledge_stat":
            d = kw["end_date"]
            return [{"ts_code": c, "end_date": d, "pledge_count": 2, "unrest_pledge": 1.0, "rest_pledge": 0.5,
                     "total_share": 100.0, "pledge_ratio": 1.5} for c in ("000001.SZ", "600519.SH", "999999.SZ")]
        if api == "stk_holdernumber":
            return [{"ts_code": f"{i:06d}.SZ", "ann_date": "20261125", "end_date": "20261120",
                     "holder_num": 1000 + i} for i in range(1, 8)]
        if api == "cyq_perf":
            d = kw["trade_date"]
            return [{"ts_code": c, "trade_date": d, "his_low": 1, "his_high": 2, "cost_5pct": 1.1, "cost_15pct": 1.2,
                     "cost_50pct": 1.5, "cost_85pct": 1.8, "cost_95pct": 1.9, "weight_avg": 1.5, "winner_rate": 55.0}
                    for c in ("000001.SZ", "600519.SH", "000007.SZ", "830001.BJ")]

    def __getattr__(self, api):
        def call(fields=None, offset=0, **kw):
            self.calls.append((api, kw, offset))
            rows = self._rows(api, kw)[offset:offset + self.page]
            return pd.DataFrame(rows)
        return call


@pytest.fixture
def env(monkeypatch, tmp_path):
    pro = FakePro()
    monkeypatch.setattr(ta, "_pro", lambda: pro)
    monkeypatch.setattr(ta, "_throttle", lambda: None)
    monkeypatch.setattr(tc, "_open_dates", OPEN)
    c = sqlite3.connect(str(tmp_path / "t.db"))
    c.executescript("""
        CREATE TABLE stock_pledge_stat (stock_id INTEGER, end_date TEXT, pledge_count INTEGER, unrest_pledge REAL,
            rest_pledge REAL, total_share REAL, pledge_ratio REAL, PRIMARY KEY (stock_id, end_date));
        CREATE TABLE stock_holdernumber (stock_id INTEGER, ann_date TEXT, end_date TEXT, holder_num INTEGER,
            PRIMARY KEY (stock_id, ann_date, end_date));
        CREATE TABLE stock_cyq_perf (stock_id INTEGER, trade_date TEXT, his_low REAL, his_high REAL, cost_5pct REAL,
            cost_15pct REAL, cost_50pct REAL, cost_85pct REAL, cost_95pct REAL, weight_avg REAL, winner_rate REAL,
            PRIMARY KEY (stock_id, trade_date));
    """)
    stocks = [(1, "000001", "SZ"), (2, "600519", "SH"), (7, "000007", "SZ")]   # 在册股票
    return pro, c, stocks


def test_week_last_days(monkeypatch):
    monkeypatch.setattr(tc, "_open_dates", OPEN)
    assert tes._week_last_days("20261123", "20261204") == ["20261127", "20261203"]


def test_pledge_stat_by_week(env):
    pro, c, stocks = env
    r = tes.sync_pledge_stat(c, stocks, "20261123", "20261204")
    assert r == {"rows": 4, "weeks": 2}                                           # 2 周 × 在册 2 只
    got = c.execute("SELECT stock_id, end_date, pledge_count FROM stock_pledge_stat ORDER BY end_date, stock_id").fetchall()
    assert got == [(1, "2026-11-27", 2), (2, "2026-11-27", 2), (1, "2026-12-03", 2), (2, "2026-12-03", 2)]
    assert all("ts_code" not in kw for _, kw, _ in pro.calls)                    # 全市场,不传代码
    assert len(pro.calls) == 4                                                    # 每周 3 行一页 + 空页


def test_holdernumber_paged(env):
    pro, c, stocks = env
    r = tes.sync_holdernumber(c, stocks, "20261123", "20261204")
    assert r == {"rows": 2}                                                       # 7 条里在册的 000001、000007
    assert [o for _, _, o in pro.calls] == [0, 3, 6, 7]                           # 翻页直到空页
    assert c.execute("SELECT stock_id, holder_num FROM stock_holdernumber ORDER BY stock_id").fetchall() == [(1, 1001), (7, 1007)]


def test_cyq_perf_by_day(env):
    pro, c, stocks = env
    r = tes.sync_cyq_perf(c, stocks, "20261201", "20261204")
    assert r == {"rows": 9, "days": 3}                                            # 3 个交易日 × 在册 3 只
    assert sorted({kw["trade_date"] for _, kw, _ in pro.calls}) == ["20261201", "20261202", "20261203"]
    assert c.execute("SELECT COUNT(*), MAX(trade_date) FROM stock_cyq_perf").fetchone() == (9, "2026-12-03")
