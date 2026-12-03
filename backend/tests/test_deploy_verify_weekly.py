"""deploy_verify --stage weekly:解析周度分步日志(进行中 / 已结束),判定龙虎榜、ETF、状态。不联网,临时目录。"""
from __future__ import annotations

import json
import os
import sqlite3
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import scripts.deploy_verify as dv  # noqa: E402

HEAD = """03:00:05  ════ weekly 开始 ════
03:00:05  ▶ prune_logs 开始
03:00:06  ✓ prune_logs 1s {'deleted': 3}
03:00:06  ▶ earnings_alerts 开始
03:00:17  ✓ earnings_alerts 11s 完成
03:00:17  ▶ disclosure_dates 开始
03:00:26  ✓ disclosure_dates 9s 完成
03:00:26  ▶ us_etf_profile 开始
03:01:40  ✓ us_etf_profile 74s 完成
03:01:40  · us_etf_intros 跳过:AFR_WEEKLY_ETF_INTROS 未开启(LLM)
03:01:40  ▶ lhb_recent 开始
03:01:48  ✓ lhb_recent 8s {'days': 6, 'watch_rows': 296}
03:01:48  ▶ etf_pool 开始
03:02:30  ✓ etf_pool 42s ok
03:02:30  ▶ etf_flow 开始
03:02:50  ✓ etf_flow 20s ok
03:02:50  ▶ etf_valuation 开始
03:04:00  ✗ etf_valuation 70s 失败: exit=1 boom
03:04:00  ▶ etf_score 开始
03:04:30  ✓ etf_score 30s ok
03:04:30  ▶ astock_health 开始
03:05:00  ✓ astock_health 30s ok
03:05:00  ▶ macro 开始
"""
TAIL = """03:06:00  ✓ macro 60s ok
03:06:00  ▶ tushare_events 开始
03:06:01     · tushare pledge_detail 开始
03:06:31     · tushare pledge_detail 30s {'rows': 10}
03:06:31     · tushare pledge_stat(逐股) 开始
04:36:31     · tushare pledge_stat(逐股) 5400s {'rows': 5000}
04:36:31  ✓ tushare_events 5431s ok
04:36:31  · 新闻覆盖统计 2s {}
04:36:33  ════ weekly 结束 5548s ok=False ════
"""


@pytest.fixture
def env(tmp_path, monkeypatch):
    (tmp_path / "data" / "logs").mkdir(parents=True)
    db = tmp_path / "afr.db"
    conn = sqlite3.connect(db)
    conn.executescript("""
        CREATE TABLE stock_daily_quotes (trade_date TEXT, close REAL);
        INSERT INTO stock_daily_quotes VALUES ('2026-12-04', 1.0);
        CREATE TABLE lhb_daily (trade_date TEXT); INSERT INTO lhb_daily VALUES ('2026-12-04');
        CREATE TABLE lhb_market_daily (trade_date TEXT); INSERT INTO lhb_market_daily VALUES ('2026-12-03');
        CREATE TABLE earnings_express (ann_date TEXT); CREATE TABLE earnings_forecast (ann_date TEXT);
    """)
    conn.commit()
    conn.close()
    monkeypatch.setattr(dv, "ROOT", tmp_path)
    monkeypatch.setattr(dv, "ro", lambda: sqlite3.connect(f"file:{db}?mode=ro", uri=True))
    monkeypatch.setattr(dv, "_results", [])
    return tmp_path


def _write(env, text, status=None):
    (env / "data" / "logs" / "weekly_20261206.log").write_text(text, encoding="utf-8")
    st = {"last_weekly_status": "timeout", "last_weekly_status_at": "2026-11-29 09:00", "last_weekly_sync_date": "2026-12-06"}
    if status:
        st.update(last_weekly_status=status, last_weekly_status_at="2026-12-06 04:36", last_weekly_detail="ok=False")
    (env / "data" / "scheduler_state.json").write_text(json.dumps(st), encoding="utf-8")


def _res():
    return {name: (tag, detail) for tag, name, detail in dv._results}


def test_parse_job_log_finished(tmp_path):
    p = tmp_path / "w.log"
    p.write_text("03:00:00  ════ weekly 开始 ════\n03:00:01  ▶ x 开始\n" + HEAD + TAIL, encoding="utf-8")  # 重跑以最后一次为准
    lg = dv.parse_job_log(p)
    assert lg["start"] == "03:00:05" and lg["end"] == "04:36:33" and "x" not in lg["steps"]
    assert lg["steps"]["lhb_recent"]["secs"] == 8 and lg["steps"]["etf_valuation"]["ok"] is False
    assert lg["subs"]["pledge_stat(逐股)"]["secs"] == 5400


def test_stage_weekly_in_progress(env):
    _write(env, HEAD)
    dv.stage_weekly("2026-12-06")
    r = _res()
    assert r["正在跑的步骤"][1].startswith("macro")
    assert r["lhb_recent 1 分钟内跑完"][0] == "PASS"
    assert r["ETF 四步 + 接口巡检都跑到"][0] == "PASS"  # etf_valuation 失败也算跑到
    assert "V5 主流程跑到 tushare_events" not in r  # 进行中不判
    assert r["lhb_daily 最新日期跟上最新交易日"][0] == "PASS"
    assert r["lhb_market_daily 最新日期跟上最新交易日"][0] == "FAIL"
    assert r["last_weekly_status(上次)"][0] == "INFO"
    assert "etf_valuation" in r["失败的步骤"][1]


def test_stage_weekly_finished(env):
    _write(env, HEAD + TAIL, status="partial")
    dv.stage_weekly("2026-12-06")
    r = _res()
    assert r["V5 主流程跑到 tushare_events"][0] == "PASS"
    assert r["last_weekly_status(本次)"][0] == "PASS"
    assert "pledge_stat(逐股)=5400s" in r["用时 · Tushare 事件子项"][1]
    assert "regime_pipeline=未到" in r["用时 · V5 主流程"][1]


def test_stage_weekly_missing_log(env):
    dv.stage_weekly("2026-12-06")
    assert _res()["周度分步日志"][0] == "FAIL"
