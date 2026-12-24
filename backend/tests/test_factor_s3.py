"""S3 增量计算 + 中性化 + 正交化"""
from __future__ import annotations

import math
import sqlite3

import pytest


@pytest.fixture()
def s3_db(tmp_path, monkeypatch):
    db_path = tmp_path / "s3.db"
    monkeypatch.setenv("TESTING", "1")
    import config

    path = str(db_path)
    monkeypatch.setattr(config, "DB_PATH", path)
    monkeypatch.setattr(config, "FACTOR_NEUTRALIZE_ENABLED", True)
    for mod in (
        "services.factor_incremental",
        "services.factor_neutralize",
        "services.factor_orthogonal",
        "services.factor_factory",
        "services.factor_values_wide",
        "services.factor_quality",
        "services.financial_calendar",
    ):
        try:
            monkeypatch.setattr(f"{mod}.DB_PATH", path)
        except AttributeError:
            pass

    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE stocks (
            id INTEGER PRIMARY KEY, code TEXT, name TEXT, is_active INTEGER DEFAULT 1,
            industry_sw TEXT, industry TEXT
        );
        CREATE TABLE factor_registry (factor_id TEXT PRIMARY KEY, name TEXT, category TEXT, formula TEXT);
        CREATE TABLE factor_values (
            stock_id INTEGER, date TEXT, factor_id TEXT, value REAL, rank INTEGER,
            PRIMARY KEY (stock_id, date, factor_id)
        );
        CREATE TABLE comprehensive_scores (
            stock_id INTEGER, calc_date TEXT, composite_score REAL, fundamental_score REAL,
            technical_score REAL, sentiment_score REAL, capital_score REAL,
            policy_score REAL, mood_score REAL, val_score REAL
        );
        CREATE TABLE stock_daily_quotes (
            stock_id INTEGER, trade_date TEXT, close REAL, adj_close REAL,
            volume REAL, change_pct REAL, is_suspended INTEGER DEFAULT 0
        );
        CREATE TABLE valuation_snapshots (
            stock_id INTEGER, as_of_date TEXT, market_cap REAL
        );
        CREATE TABLE financial_calendar (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            stock_id INTEGER NOT NULL,
            period_end_date TEXT NOT NULL,
            report_type TEXT DEFAULT 'annual',
            disclosure_date TEXT NOT NULL,
            source TEXT NOT NULL DEFAULT 'conservative+45',
            UNIQUE(stock_id, period_end_date, report_type)
        );
        INSERT INTO stocks VALUES
            (1,'A','A',1,'银行','银行'),
            (2,'B','B',1,'银行','银行'),
            (3,'C','C',1,'医药','医药'),
            (4,'D','D',1,'医药','医药'),
            (5,'E','E',1,'电子','电子'),
            (6,'F','F',1,'电子','电子'),
            (7,'G','G',1,'食品','食品'),
            (8,'H','H',1,'食品','食品');
        INSERT INTO factor_registry VALUES ('F009','mom','t',''),('F010','vol','t','');
        INSERT INTO comprehensive_scores VALUES
            (1,'2026-05-29',80,70,60,50,40,30,20,10),
            (2,'2026-05-29',75,65,55,45,35,25,15,5),
            (3,'2026-05-29',70,60,50,40,30,20,10,8),
            (4,'2026-05-29',65,55,45,35,25,15,8,6),
            (5,'2026-05-29',60,50,40,30,20,10,6,4),
            (6,'2026-05-29',55,45,35,25,15,8,4,2),
            (7,'2026-05-29',50,40,30,20,10,6,2,1),
            (8,'2026-05-29',45,35,25,15,8,4,1,0);
        INSERT INTO stock_daily_quotes
        SELECT id, '2026-05-29', 10.0, 10.0, 1e6, 0, 0 FROM stocks;
        INSERT INTO stock_daily_quotes
        SELECT id, '2026-05-28', 9.5, 9.5, 1e6, 0, 0 FROM stocks;
        """
    )
    # 30 days history for technical factors
    for sid in range(1, 9):
        for d in range(30):
            conn.execute(
                """INSERT INTO stock_daily_quotes
                   (stock_id, trade_date, close, adj_close, volume, change_pct)
                   VALUES (?,?,?,?,?,?)""",
                (sid, f"2026-05-{29-d:02d}" if 29 - d >= 1 else f"2026-04-{30 + (29-d):02d}", 10 + d * 0.01, 10 + d * 0.01, 1e6, 0),
            )
    conn.commit()
    conn.close()
    return db_path


def test_incremental_compute(s3_db):
    import importlib
    import services.factor_incremental as fi

    importlib.reload(fi)
    r = fi.compute_factors_incremental()
    assert "error" not in r
    assert r["mode"] == "incremental"
    assert r["cells_written"] > 0

    conn = sqlite3.connect(s3_db)
    n = conn.execute("SELECT COUNT(*) FROM factor_values WHERE date='2026-05-29'").fetchone()[0]
    log = conn.execute("SELECT mode FROM factor_compute_log ORDER BY id DESC LIMIT 1").fetchone()
    conn.close()
    assert n > 0
    assert log[0] == "incremental"


def test_neutralize_factor(s3_db):
    """31 个行业都要去干净(以前按名字只留前 19 个);市值用当天的(以前用最新的);没有市值的不写。"""
    conn = sqlite3.connect(s3_db)
    cols = [r[1] for r in conn.execute("PRAGMA table_info(stocks)")]
    conn.execute("DELETE FROM factor_values")
    ind = {}
    for sid in range(1, 187):
        ind[sid] = f"行业{sid % 31:02d}"
        row = {"id": sid, "code": f"{600000 + sid}", "name": f"股{sid}", "industry_sw": ind[sid], "is_active": 1}
        row = {k: v for k, v in row.items() if k in cols}
        conn.execute(f"INSERT OR REPLACE INTO stocks ({','.join(row)}) VALUES ({','.join('?' * len(row))})", list(row.values()))
        size = 1e9 * (1 + sid * 7 % 100)
        conn.execute("INSERT INTO factor_values VALUES (?, '2026-05-29', 'F009', ?, NULL)",
                     (sid, 50.0 * (sid % 31) + 20 * math.log(size) + sid % 5))
        if sid != 7:
            conn.executemany("INSERT INTO valuation_snapshots VALUES (?, ?, ?)",
                             [(sid, "2026-05-29", size), (sid, "2026-06-30", 1e9 * (1 + sid * 13 % 97))])
    conn.commit()
    conn.close()

    import services.factor_neutralize as fn

    r = fn.neutralize_factor("F009", max_dates=1)
    assert r["output_factor_id"] == "F009_N" and r["cells_written"] == 185
    conn = sqlite3.connect(s3_db)
    v = dict(conn.execute("SELECT stock_id, value FROM factor_values WHERE factor_id='F009_N' AND date='2026-05-29'"))
    conn.close()
    assert 7 not in v
    for k in set(ind.values()):
        x = [v[i] for i in v if ind[i] == k]
        assert abs(sum(x) / len(x)) < 0.05
    assert max(abs(x) for x in v.values()) < 5                                       # 行业和市值的部分都去掉了,只剩 sid % 5


def _put(db, values: dict):
    conn = sqlite3.connect(db)
    for fid, vals in values.items():
        conn.executemany("INSERT INTO factor_values VALUES (?, '2026-05-29', ?, ?, NULL)",
                         [(i, fid, float(v)) for i, v in enumerate(vals, 1)])
    conn.commit()
    conn.close()


def test_orthogonalize_factors(s3_db):
    from services.factor_orthogonal import orthogonalize_factors

    _put(s3_db, {"F009": [1, 2, 3, 4, 5, 6, 7, 8], "F010": [2, 1, 4, 3, 6, 5, 8, 9]})
    r = orthogonalize_factors(["F009", "F010"], max_dates=1)
    assert r["cells_written"] == 16 and len(r["output_factors"]) == 2 and r["vif_before"]["F009"] > 5
    # 同一组参数重跑沿用编号,换方法另给编号
    assert orthogonalize_factors(["F009", "F010"], max_dates=1)["output_factors"] == r["output_factors"]
    seq = orthogonalize_factors(["F009", "F010"], max_dates=1, method="sequential")
    assert not set(seq["output_factors"]) & set(r["output_factors"])


def test_orthogonalize_collinear_registers_nothing(s3_db):
    from services.factor_orthogonal import orthogonalize_factors

    _put(s3_db, {"F009": range(1, 9), "F010": range(2, 18, 2)})
    assert "共线" in orthogonalize_factors(["F009", "F010"], max_dates=1)["error"]
    conn = sqlite3.connect(s3_db)
    assert conn.execute("SELECT COUNT(*) FROM factor_registry WHERE category='正交'").fetchone()[0] == 0
    conn.close()


def test_orthogonalize_methods():
    import numpy as np

    from services.factor_orthogonal import orthogonalize

    rng = np.random.default_rng(0)
    a = rng.normal(size=500)
    x = np.column_stack([a, 0.8 * a + 0.6 * rng.normal(size=500), rng.normal(size=500) + 3])
    z = (x - x.mean(0)) / x.std(0)
    for m in ("lowdin", "sequential"):
        assert np.allclose(np.corrcoef(orthogonalize(x, m).T), np.eye(3), atol=1e-8)
    perm = [2, 0, 1]
    assert np.allclose(orthogonalize(x[:, perm]), orthogonalize(x)[:, perm])           # 对称:和顺序无关
    seq = orthogonalize(x, "sequential")
    assert np.allclose(seq[:, 0], z[:, 0])                                             # 顺序法:第一个原样保留
    assert not np.allclose(orthogonalize(x[:, perm], "sequential"), seq[:, perm])
