"""factor_oos.factor_panels:整块读成 DataFrame、研究用途取长历史(默认 750 个有标签的日期)。临时库,不联网。"""
from __future__ import annotations

import os
import sqlite3
import sys

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from services import factor_oos as fo  # noqa: E402

DAYS = pd.bdate_range("2023-01-02", periods=60).strftime("%Y-%m-%d").tolist()


def _db(tmp_path, n_stocks=8):
    db = str(tmp_path / "p.db")
    c = sqlite3.connect(db)
    c.executescript("""
        CREATE TABLE stocks (id INTEGER PRIMARY KEY, code TEXT, list_date TEXT, is_active INTEGER DEFAULT 1);
        CREATE TABLE stock_daily_quotes (stock_id INTEGER, trade_date TEXT, close REAL, adj_close REAL,
                                         is_suspended INTEGER DEFAULT 0);
        CREATE TABLE factor_values (stock_id INTEGER, date TEXT, factor_id TEXT, value REAL);
    """)
    rng = np.random.default_rng(0)
    for i in range(1, n_stocks + 1):
        code = f"{600000 + i}"
        list_date = DAYS[20] if i == 1 else "2000-01-01"            # 1 号股票第 20 天才上市
        c.execute("INSERT INTO stocks VALUES (?,?,?,1)", (i, code, list_date))
        px = 10 * np.cumprod(1 + rng.normal(0, 0.02, len(DAYS)))
        for d, p in zip(DAYS, px):
            c.execute("INSERT INTO stock_daily_quotes VALUES (?,?,?,?,0)", (i, d, p, p))
            c.execute("INSERT INTO factor_values VALUES (?,?,?,?)", (i, d, "F900", float(i)))
    c.commit()
    c.close()
    return db


def _fwd_manual(db, code, d, fd, lag):
    c = sqlite3.connect(db)
    s = pd.read_sql_query("SELECT q.trade_date, q.adj_close FROM stock_daily_quotes q JOIN stocks s ON s.id=q.stock_id "
                          "WHERE s.code=? ORDER BY q.trade_date", c, params=(code,)).set_index("trade_date")["adj_close"]
    c.close()
    i = s.index.get_loc(d)
    return round((s.iloc[i + lag + fd] / s.iloc[i + lag] - 1) * 100, 4)


def test_panels_forward_lifecycle_and_max_dates(tmp_path, monkeypatch):
    db = _db(tmp_path)
    monkeypatch.setattr(fo, "entry_lag", lambda: 1)
    panels, fwd = fo.factor_panels(["F900"], 5, max_dates=None, db_path=db)
    p = panels["F900"]
    assert p.index[-1] == DAYS[-1 - 6]                                    # 最后 lag+fd 天没有标签
    assert p.loc[DAYS[10], "600001"] != p.loc[DAYS[10], "600001"]          # 上市前不算
    assert p.loc[DAYS[25], "600001"] == 1.0
    assert fwd.loc[DAYS[3], "600002"] == pytest.approx(_fwd_manual(db, "600002", DAYS[3], 5, 1))
    p2, _ = fo.factor_panels(["F900"], 5, max_dates=10, db_path=db)
    assert list(p2["F900"].index) == list(p.index[-10:])                  # 只留最近 10 个有标签的日期


def test_days_with_fewer_than_5_stocks_dropped(tmp_path, monkeypatch):
    db = _db(tmp_path, n_stocks=5)
    monkeypatch.setattr(fo, "entry_lag", lambda: 1)
    p = fo.factor_panels(["F900"], 5, max_dates=None, db_path=db)[0]["F900"]
    assert p.index[0] == DAYS[20]                                         # 前 20 天只有 4 只活着
    assert fo.factor_panels(["F999"], 5, db_path=db)[0]["F999"].empty     # 没有的因子:空表,不报错


def test_arctic_factor_tech_not_capped_by_page_history(tmp_path, monkeypatch):
    """开了 AFR_FACTOR_ENGINE=arctic 时技术因子读 factor_tech,长度按 max_dates,不受 AFR_FACTOR_HISTORY_DAYS 限制。"""
    pytest.importorskip("arcticdb")
    from services import arctic_store as st
    from services import factor_tech

    db = _db(tmp_path)
    uri = f"lmdb://{tmp_path / 'arctic'}?map_size=1GB"
    lib = st.get_library(st.LIB_CN, uri=uri)
    idx = pd.MultiIndex.from_product([pd.to_datetime(DAYS), [f"{600000 + i}.SH" for i in range(1, 9)]], names=st.INDEX)
    lib.write(factor_tech.FACTOR_TECH, pd.DataFrame({"F010": np.arange(len(idx), dtype=float)}, index=idx))
    monkeypatch.setattr(st, "get_library", lambda *a, **k: lib)
    monkeypatch.setenv("AFR_FACTOR_ENGINE", "arctic")
    monkeypatch.setenv("AFR_FACTOR_HISTORY_DAYS", "5")
    monkeypatch.setattr(fo, "entry_lag", lambda: 1)
    p = fo.factor_panels(["F010"], 5, max_dates=None, db_path=db)[0]["F010"]
    assert len(p) == len(DAYS) - 6 and p.index[0] == DAYS[0]              # 全部有标签的日子,不是 5 天
