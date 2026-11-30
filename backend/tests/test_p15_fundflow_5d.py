"""P15 第二批:main_net_5d 滚动汇总改为 UPDATE…FROM(原相关子查询 O(N²),每日 Tushare 步因此超时)。"""
from __future__ import annotations

import importlib.util
import random
import sqlite3
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

_spec = importlib.util.spec_from_file_location(
    "tushare_bulk_backfill", Path(__file__).resolve().parents[1] / "scripts" / "tushare_bulk_backfill.py"
)
tbb = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tbb)

DDL = """CREATE TABLE stock_fund_flow_daily (
    id INTEGER PRIMARY KEY AUTOINCREMENT, stock_id INTEGER NOT NULL, trade_date TEXT NOT NULL,
    main_net_inflow REAL, super_large_inflow REAL, main_net_5d REAL, source TEXT,
    UNIQUE(stock_id, trade_date))"""


def _db(n_stocks: int, n_days: int, seed: int = 1) -> sqlite3.Connection:
    rnd = random.Random(seed)
    c = sqlite3.connect(":memory:")
    c.execute(DDL)
    days = [f"2026-{m:02d}-{d:02d}" for m in range(1, 13) for d in range(1, 29)][:n_days]
    rows = [
        (sid, day, None if rnd.random() < 0.05 else rnd.uniform(-1e8, 1e8))
        for day in days  # 按日插入,rowid 与 (stock, date) 顺序不一致,贴近真实表
        for sid in range(1, n_stocks + 1)
    ]
    c.executemany("INSERT INTO stock_fund_flow_daily (stock_id, trade_date, main_net_inflow) VALUES (?,?,?)", rows)
    return c


def _expected(c: sqlite3.Connection) -> dict:
    by: dict[int, list] = {}
    for sid, d, v in c.execute("SELECT stock_id, trade_date, main_net_inflow FROM stock_fund_flow_daily ORDER BY stock_id, trade_date"):
        by.setdefault(sid, []).append((d, v))
    out = {}
    for sid, seq in by.items():
        for i, (d, _) in enumerate(seq):
            vals = [v for _, v in seq[max(0, i - 4): i + 1] if v is not None]
            out[(sid, d)] = sum(vals) if vals else None
    return out


def test_rolling_5d_matches_python_reference():
    c = _db(40, 30)
    tbb._update_main_net_5d(c, list(range(1, 41)))
    got = {(s, d): v for s, d, v in c.execute("SELECT stock_id, trade_date, main_net_5d FROM stock_fund_flow_daily")}
    exp = _expected(c)
    assert got.keys() == exp.keys()
    for k, v in exp.items():
        assert (got[k] is None and v is None) or abs(got[k] - v) < 1e-3, k


def test_only_listed_stocks_updated():
    c = _db(5, 10)
    tbb._update_main_net_5d(c, [1, 2])
    assert c.execute("SELECT COUNT(*) FROM stock_fund_flow_daily WHERE stock_id>2 AND main_net_5d IS NOT NULL").fetchone()[0] == 0
    assert c.execute("SELECT COUNT(*) FROM stock_fund_flow_daily WHERE stock_id<=2 AND main_net_5d IS NULL").fetchone()[0] == 0


def test_rolling_5d_is_not_quadratic():
    """6 万行:旧写法约 30 秒,新写法应不到 1 秒(给足余量取 5 秒)。"""
    c = _db(500, 120)
    t = time.perf_counter()
    tbb._update_main_net_5d(c, list(range(1, 501)))
    assert time.perf_counter() - t < 5
