"""评分历史回填的前填:不再把基本面动量写进 F003(技术面)、基本面因子综合写进 F001(综合分)。"""
import sqlite3


def test_forward_fill_skips_f001_f003(tmp_path, monkeypatch):
    from services import score_history_expand as she

    c = sqlite3.connect(tmp_path / "s.db")
    c.executescript("""
        CREATE TABLE stocks (id INTEGER PRIMARY KEY, code TEXT, is_active INTEGER);
        CREATE TABLE factor_scores (stock_id INTEGER, calc_date TEXT, composite_score REAL,
            profitability_score REAL, momentum_score REAL, value_score REAL);
        CREATE TABLE factor_values (stock_id INTEGER, date TEXT, factor_id TEXT, value REAL, rank INTEGER,
            PRIMARY KEY (stock_id, date, factor_id));
        INSERT INTO stocks VALUES (1, '600000', 1);
        INSERT INTO factor_scores VALUES (1, '2026-05-01', 70, 60, 33, 40);
    """)
    written = []
    monkeypatch.setattr(she, "_upsert_factor", lambda conn, sid, dt, fid, v: written.append((fid, v)))
    she._forward_fill_score_factors(c, ["2026-05-04"])
    assert sorted(written) == [("F002", 70.0)]  # F002 = 综合分 70,不是盈利单项 60;F008 不再拿估值单项 40 顶替
