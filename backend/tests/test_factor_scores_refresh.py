"""factor_scores_refresh:写库前备份、只改最新评分日的基本面分、--restore 原样恢复(临时库 + 假引擎)。"""
import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import factor_scores_refresh as fsr  # noqa: E402
from db_util import connect_db  # noqa: E402

TODAY = "2026-12-12"


@pytest.fixture
def conn(tmp_path, monkeypatch):
    c = connect_db(write=True, path=str(tmp_path / "t.db"))
    c.executescript("""
        CREATE TABLE factor_scores (id INTEGER PRIMARY KEY AUTOINCREMENT, stock_id INT NOT NULL, calc_date TEXT NOT NULL,
            profitability_score REAL, growth_score REAL, safety_score REAL, value_score REAL, composite_score REAL,
            score_detail_json TEXT DEFAULT '{}', momentum_score REAL, debate_locked INTEGER DEFAULT 0,
            UNIQUE(stock_id, calc_date));
        CREATE TABLE comprehensive_scores (id INTEGER PRIMARY KEY, stock_id INT, calc_date TEXT, fundamental_score REAL);
        INSERT INTO factor_scores (stock_id, calc_date, growth_score, momentum_score, composite_score)
            VALUES (1, '2026-07-01', 50, 50, 55.0), (2, '2026-07-01', 50, 50, 60.0);
        INSERT INTO comprehensive_scores (stock_id, calc_date, fundamental_score)
            VALUES (1, '2026-12-10', 55.0), (2, '2026-12-10', 60.0), (1, '2026-12-11', 55.0), (2, '2026-12-11', 60.0);
    """)
    c.commit()
    monkeypatch.setattr(fsr, "_today", lambda: TODAY)

    class FakeEngine:
        def __init__(self, cn):
            self.cn = cn

        def _active_stock_ids(self):
            return [1, 2]

        def calculate_all(self, ids, sync_comprehensive=True):
            assert sync_comprehensive is False
            out = []
            for sid in ids:
                comp = 70.0 + sid
                self.cn.execute("INSERT OR REPLACE INTO factor_scores (stock_id, calc_date, growth_score, momentum_score,"
                                " composite_score) VALUES (?,?,?,?,?)", (sid, TODAY, 66.0, 77.0, comp))
                self.cn.commit()
                out.append({"stock_id": sid, "composite_score": comp})
            return out

    monkeypatch.setitem(sys.modules, "services.factor_engine", types.SimpleNamespace(FactorEngine=FakeEngine))
    yield c
    c.close()


def _fund(c, d):
    return dict(c.execute("SELECT stock_id, fundamental_score FROM comprehensive_scores WHERE calc_date=?", (d,)).fetchall())


def test_apply_then_restore(conn):
    r = fsr.apply(conn, "20261212")
    assert r["factor_scores_write_date"] == TODAY and r["comprehensive_date"] == "2026-12-11"
    assert r["computed"] == 2 and r["comprehensive_updated"] == 2 and r["factor_scores_rows_today"] == 2
    assert _fund(conn, "2026-12-11") == {1: 71.0, 2: 72.0}
    assert _fund(conn, "2026-12-10") == {1: 55.0, 2: 60.0}  # 更早的评分日不动

    with pytest.raises(SystemExit):
        fsr.apply(conn, "20261212")  # 同一个 TAG 不能写两次

    r = fsr.restore(conn, "20261212")
    assert r["factor_scores_deleted"] == 2 and r["factor_scores_restored"] == 0
    assert _fund(conn, "2026-12-11") == {1: 55.0, 2: 60.0}
    assert conn.execute("SELECT COUNT(*) FROM factor_scores WHERE calc_date=?", (TODAY,)).fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM factor_scores").fetchone()[0] == 2


def test_bad_tag():
    with pytest.raises(SystemExit):
        fsr._tag_ok("12/12")
