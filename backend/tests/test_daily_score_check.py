"""每日任务:评分残缺当天就能看到;龙虎榜每天拉、在 V5 评分之前。"""
import inspect

import pytest

import db_util
from services import scheduler as sch


@pytest.fixture()
def scores(tmp_path, monkeypatch):
    import sqlite3

    db = tmp_path / "t.db"
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE comprehensive_scores (stock_id INT, calc_date TEXT, composite_v5 REAL)")
    c.commit()
    monkeypatch.setattr(db_util, "connect_db", lambda *a, **k: sqlite3.connect(db))
    return lambda day, full, empty: (c.executemany("INSERT INTO comprehensive_scores VALUES (1,?,?)", [(day, 50.0)] * full + [(day, None)] * empty), c.commit())


def test_scores_missing(scores):
    scores("2026-10-22", 95, 5)
    scores("2026-10-23", 0, 100)
    scores("2026-10-26", 50, 50)
    assert sch._scores_missing("2026-10-22") is None and sch._scores_missing("2026-10-26") is None
    assert "100/100" in sch._scores_missing("2026-10-23") and "一行评分都没有" in sch._scores_missing("2026-10-27")


def test_missing_scores_mark_the_day_partial():
    assert not sch.daily_ok(f"2026-10-23 自动任务: {sch.FAILED_STEPS_MARK}1):V5评分残缺 …") and sch.daily_ok("2026-10-23 自动任务: 备份OK")


def test_step_order():
    src = inspect.getsource(sch.run_daily_tasks)
    at = [src.index(x) for x in ('"▶ 龙虎榜"', '"▶ V5日常"', '"▶ 维度同步"', "_scores_missing(today)", '"▶ 模拟盘快照/入队"')]
    assert at == sorted(at)
