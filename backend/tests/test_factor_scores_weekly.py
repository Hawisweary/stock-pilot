"""基本面每周重算:每个自然周第一个交易日一次、漏了自动补、零星写入不算;状态摘要不再截断到 300 字(临时库 + 假引擎)。"""
import json
import sys
import types
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import services.batch_score_guard as guard  # noqa: E402
import services.factor_scores_weekly as fw  # noqa: E402
import services.trade_calendar as tc  # noqa: E402
from db_util import connect_db  # noqa: E402

MON, TUE, SAT = date(2026, 12, 21), date(2026, 12, 22), date(2026, 12, 19)


@pytest.fixture
def db(tmp_path, monkeypatch):
    path = str(tmp_path / "t.db")
    c = connect_db(write=True, path=path)
    c.executescript("""
        CREATE TABLE stocks (id INTEGER PRIMARY KEY, is_active INTEGER);
        CREATE TABLE factor_scores (stock_id INT, calc_date TEXT, composite_score REAL, UNIQUE(stock_id, calc_date));
        CREATE TABLE comprehensive_scores (stock_id INT, calc_date TEXT, fundamental_score REAL);
        INSERT INTO stocks VALUES (1,1),(2,1),(3,1),(4,1),(5,0);
        INSERT INTO factor_scores VALUES (1,'2026-12-12',50),(2,'2026-12-12',50),(3,'2026-12-12',50),(4,'2026-12-12',50);
        INSERT INTO comprehensive_scores VALUES (1,'2026-12-18',50),(1,'2026-12-21',50),(2,'2026-12-21',NULL);
    """)
    c.commit()
    monkeypatch.setattr(fw, "connect_db", lambda *a, **k: connect_db(write=True, path=path))
    monkeypatch.setattr(tc, "_open_dates", {"2026-12-18", "2026-12-21", "2026-12-22", "2026-12-28"})
    monkeypatch.setattr(guard, "can_run_sync", lambda: (True, "ok"))
    runs = []

    class FakeEngine:
        today = MON

        def __init__(self, cn):
            self.cn = cn

        def _active_stock_ids(self):
            return [1, 2, 3, 4]

        def calculate_all(self, ids, sync_comprehensive=True):
            assert sync_comprehensive is False
            runs.append(self.today)
            out = []
            for sid in ids[:3]:
                self.cn.execute("INSERT OR REPLACE INTO factor_scores VALUES (?,?,?)", (sid, self.today.isoformat(), 70.0 + sid))
                out.append({"stock_id": sid, "composite_score": 70.0 + sid})
            self.cn.commit()
            return out + [{"stock_id": 4, "error": "x"}]

    monkeypatch.setitem(sys.modules, "services.factor_engine", types.SimpleNamespace(FactorEngine=FakeEngine))
    yield c, runs, FakeEngine
    c.close()


def test_first_trading_day_runs_once(db):
    c, runs, _ = db
    assert fw.refresh_if_due("2026-12-18", today=SAT) == ""                 # 非交易日不算
    r = fw.refresh_if_due("2026-12-21", today=MON)
    assert r == "3股,失败1,改当日评分2" and runs == [MON]
    got = dict(c.execute("SELECT stock_id, fundamental_score FROM comprehensive_scores WHERE calc_date='2026-12-21'"))
    assert got == {1: 71.0, 2: 72.0}
    assert c.execute("SELECT fundamental_score FROM comprehensive_scores WHERE calc_date='2026-12-18'").fetchone()[0] == 50
    assert fw.refresh_if_due("2026-12-21", today=MON) == ""                 # 同一周不再算
    assert fw.refresh_if_due("2026-12-22", today=TUE) == "" and runs == [MON]


def test_missed_monday_is_caught_up(db, monkeypatch):
    c, runs, eng = db
    assert "行情不全" in fw.refresh_if_due("2026-12-18", quotes_ok=False, today=MON) and runs == []
    monkeypatch.setattr(guard, "can_run_sync", lambda: (False, "skipped: batch-fill in progress"))
    assert "batch-fill" in fw.refresh_if_due("2026-12-21", today=MON) and runs == []
    monkeypatch.setattr(guard, "can_run_sync", lambda: (True, "ok"))
    c.execute("INSERT INTO factor_scores VALUES (1,'2026-12-21',60)")       # 单只股票手动重算不算"本周已算"
    c.commit()
    eng.today = TUE
    assert fw.refresh_if_due("2026-12-22", today=TUE).startswith("3股") and runs == [TUE]


def test_state_detail_keeps_whole_daily_summary():
    from services.scheduler import _clip_detail

    d = json.dumps({"job": "daily", "ok": True, "summary": "2026-12-14→2026-12-14 " + "步" * 1500}, ensure_ascii=False)
    assert _clip_detail(d) == d and json.loads(_clip_detail(d))["ok"] is True
    long = "头" + "x" * 9000 + "尾"
    s = _clip_detail(long)
    assert s.startswith("头") and s.endswith("尾") and "省略 5002 字" in s and len(s) < 4100
    assert _clip_detail(None) == ""


def test_score_history_uses_composite_not_profitability(tmp_path, monkeypatch):
    """评分历史一步写的基本面分 / F002 必须是综合分:以前误写盈利单项,周算当天维度同步又不会改回来。"""
    import services.factor_factory as ff
    from services import score_history_expand as she

    path = str(tmp_path / "h.db")
    c = connect_db(write=True, path=path)
    c.executescript("""
        CREATE TABLE stocks (id INTEGER PRIMARY KEY, is_active INTEGER);
        CREATE TABLE stock_daily_quotes (stock_id INT, trade_date TEXT, close REAL);
        CREATE TABLE factor_scores (stock_id INT, calc_date TEXT, composite_score REAL, profitability_score REAL,
            momentum_score REAL, value_score REAL);
        CREATE TABLE factor_values (stock_id INT, factor_id TEXT, date TEXT, value REAL, UNIQUE(stock_id, factor_id, date));
        CREATE TABLE comprehensive_scores (id INTEGER PRIMARY KEY, stock_id INT, calc_date TEXT, fundamental_score REAL,
            technical_score REAL, sentiment_score REAL, capital_score REAL, policy_score REAL, mood_score REAL, val_score REAL);
        INSERT INTO stocks VALUES (1,1);
        INSERT INTO stock_daily_quotes VALUES (1,'2026-12-18',9),(1,'2026-12-21',9);
        INSERT INTO factor_scores VALUES (1,'2026-12-12',61,33,1,1),(1,'2026-12-21',72,44,1,1);
        INSERT INTO comprehensive_scores (stock_id, calc_date, technical_score) VALUES (1,'2026-12-21',55);
    """)
    c.commit()
    f002 = {}
    monkeypatch.setattr(she, "_upsert_factor", lambda cn, sid, dt, fid, v, *a: f002.__setitem__((fid, dt), v))
    monkeypatch.setattr(ff, "_backfill_score_factors", lambda cn: 0)
    she.expand_score_history(days=5, db_path=path)
    got = dict(c.execute("SELECT calc_date, fundamental_score FROM comprehensive_scores"))
    assert got == {"2026-12-18": 61.0, "2026-12-21": 72.0}        # 各日用当时最新的综合分
    assert f002[("F002", "2026-12-18")] == 61.0 and f002[("F002", "2026-12-21")] == 72.0
    c.close()


def test_failed_step_marks_daily_partial():
    from services import scheduler as sch

    ok = "2026-12-17→2026-12-17 自动任务: 估值(5292) 宏观OK "
    assert sch.daily_ok(ok)
    assert not sch.daily_ok(ok.replace("自动任务: ", f"自动任务: {sch.FAILED_STEPS_MARK}1):宏观 "))


def test_every_daily_step_reports_failure():
    """run_daily_tasks 里每个把异常写进摘要的 except 都要 _fail(),否则状态仍会显示 ok。"""
    import inspect
    import re

    from services import scheduler as sch

    src = inspect.getsource(sch.run_daily_tasks)
    blocks = re.findall(r"except Exception as (e2?):[^\n]*\n((?:[^\n]*\n){2})", src)
    missing = [b for _, b in blocks if "msg +=" in b and "_fail(" not in b]
    assert len(blocks) >= 28 and missing == []
