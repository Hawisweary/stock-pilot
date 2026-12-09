"""D7 第 2 批 ③:每日技术因子从 factor_tech 写进 SQLite(开关 AFR_FACTOR_DAILY_SOURCE)。"""
import os
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from services import factor_tech_daily as ftd


def _db(tmp_path):
    c = sqlite3.connect(tmp_path / "a.db")
    c.executescript("""
        CREATE TABLE stocks (id INTEGER PRIMARY KEY, code TEXT, is_active INT);
        CREATE TABLE factor_values (stock_id INT, date TEXT, factor_id TEXT, value REAL,
                                    PRIMARY KEY (stock_id, date, factor_id));
        CREATE TABLE eastmoney_margin (stock_id INT, date TEXT, margin_balance REAL);
        INSERT INTO stocks VALUES (1,'999001',1),(2,'999002',1),(3,'999003',1);
    """)
    # 1 号 21 天融资余额:今天 121,5 天前 116,20 天前 101
    for i in range(21):
        c.execute("INSERT INTO eastmoney_margin VALUES (1, date('2026-12-08', ?), ?)", (f"-{i} day", 121 - i))
    return c


def test_write_day_rounds_adds_margin_and_skips_missing(tmp_path, monkeypatch):
    c = _db(tmp_path)
    monkeypatch.setattr("services.factor_values_wide.upsert_wide_factor", lambda *a, **k: None)
    day = {"999001": {"F009": 3.14159, "F013": 1.0, "F023": 25.678}, "999002": {"F009": -1.005}}
    n = ftd.write_day(c, "2026-12-08", [1, 2, 3], day=day)
    got = {(s, f): v for s, f, v in c.execute("SELECT stock_id, factor_id, value FROM factor_values")}
    assert got[(1, "F009")] == 3.14 and got[(1, "F013")] == 1.0 and got[(1, "F023")] == 25.68
    assert got[(1, "F029")] == round((121 / 116 - 1) * 100, 2) and got[(1, "F030")] == round((121 / 101 - 1) * 100, 2)
    assert (2, "F009") in got and (2, "F029") not in got      # 没有融资数据就不写
    assert not any(s == 3 for s, _ in got)                      # factor_tech 没有这只:不写
    assert n == len(got) == 6


def test_write_day_returns_none_when_day_missing(tmp_path, monkeypatch):
    c = _db(tmp_path)
    monkeypatch.setattr(ftd, "tech_day", lambda dt, lib=None: None)
    assert ftd.write_day(c, "2026-12-08", [1, 2]) is None
    assert c.execute("SELECT COUNT(*) FROM factor_values").fetchone()[0] == 0


def test_switch_default_off(monkeypatch):
    monkeypatch.delenv("AFR_FACTOR_DAILY_SOURCE", raising=False)
    assert ftd.use_daily_from_tech() is False
    monkeypatch.setenv("AFR_FACTOR_DAILY_SOURCE", "arctic")
    assert ftd.use_daily_from_tech() is True
