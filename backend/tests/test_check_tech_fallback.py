"""check_tech_fallback:技术分 = 动量分时,两边都是默认值 50 的单独列出,不算进"= 动量分"。"""
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from check_tech_fallback import analyze  # noqa: E402


def _db():
    c = sqlite3.connect(":memory:")
    c.executescript("""
        CREATE TABLE comprehensive_scores (stock_id INT, calc_date TEXT, technical_score REAL);
        CREATE TABLE factor_values (stock_id INT, factor_id TEXT, date TEXT, value REAL);
        CREATE TABLE tech_analysis_cache (stock_id INT, created_at TEXT, score REAL, full_result TEXT);
        CREATE TABLE factor_scores (stock_id INT, calc_date TEXT, momentum_score REAL);
    """)
    d = "2026-12-11"
    rows = [  # stock, 技术分, 动量分
        (1, 50.0, 50.0),  # 两边都是 50 → 巧合
        (2, 50.0, 50.0),
        (3, 63.2, 63.2),  # 真相等
        (4, 71.0, 50.0),  # 不相等
    ]
    for sid, t, mom in rows:
        c.execute("INSERT INTO comprehensive_scores VALUES (?,?,?)", (sid, d, t))
        c.execute("INSERT INTO factor_values VALUES (?,?,?,?)", (sid, "F003", d, t))
        c.execute("INSERT INTO factor_scores VALUES (?,?,?)", (sid, "2026-12-10", mom))
        c.execute("INSERT INTO tech_analysis_cache VALUES (?,?,?,?)",
                  (sid, "2026-12-09 20:00:00", 12.0, '{"engine": "technical_rule_v1"}'))  # 缓存分和谁都不等
    return c


def test_ties_at_50_are_split_out():
    r = analyze(_db())
    m = r["match"]
    assert m["= 动量分(factor_scores)"]["rows"] == 1
    assert m["= 动量分但两边都是 50(默认值巧合,不算)"]["rows"] == 2
    assert m["都不相等(当天算出)"]["rows"] == 1
    assert r["momentum_is_50"] == 3
