"""评分表索引整理脚本:认重复、加覆盖索引、按记录恢复(临时库)。"""
import sqlite3

import config
from scripts import score_index_tune as sit


def _db(tmp_path):
    db = str(tmp_path / "s.db")
    c = sqlite3.connect(db)
    c.executescript(
        """CREATE TABLE comprehensive_scores (id INTEGER PRIMARY KEY, stock_id INT, calc_date TEXT,
                                              composite_v5 REAL, v5_breakdown_json TEXT, UNIQUE(stock_id, calc_date));
           CREATE INDEX idx_a ON comprehensive_scores(stock_id, calc_date DESC);
           CREATE INDEX idx_b ON comprehensive_scores(stock_id, calc_date);
           CREATE INDEX idx_keep ON comprehensive_scores(calc_date);"""
    )
    c.executemany("INSERT INTO comprehensive_scores (stock_id, calc_date, composite_v5) VALUES (?,?,?)",
                  [(s, f"2026-12-0{d}", 50.0) for s in range(1, 4) for d in range(1, 6)])
    c.commit()
    c.close()
    return db


def _names(db):
    c = sqlite3.connect(db)
    try:
        return {i["name"] for i in sit.indexes(c)}
    finally:
        c.close()


def test_preview_apply_restore(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    db = _db(tmp_path)
    before = _names(db)
    assert sit.main(["--db", db]) == 0 and _names(db) == before          # 预览不改
    assert sit.main(["--db", db, "--apply", "--tag", "t"]) == 0
    after = _names(db)
    assert "idx_a" not in after and "idx_b" not in after
    assert {"idx_keep", sit.COVER_NAME} <= after
    assert (tmp_path / "backups" / "score_index_tune_t.json").exists()
    try:
        sit.main(["--db", db, "--apply", "--tag", "t"])
        raise AssertionError("同一标签应拒绝")
    except SystemExit:
        pass
    assert sit.main(["--db", db, "--restore", "t"]) == 0
    assert _names(db) == before


def test_no_unique_key_stops(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    db = str(tmp_path / "n.db")
    c = sqlite3.connect(db)
    c.executescript("""CREATE TABLE comprehensive_scores (stock_id INT, calc_date TEXT, composite_v5 REAL);
                       CREATE INDEX idx_a ON comprehensive_scores(stock_id, calc_date);""")
    c.close()
    assert sit.main(["--db", db, "--apply", "--no-timing"]) == 2
    assert "idx_a" in _names(db)
