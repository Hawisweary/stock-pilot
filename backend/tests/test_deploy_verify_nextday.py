"""deploy_verify nextday:每日任务详情现在是子进程 JSON(可能截断),日期检查要从 summary 取。"""
from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from scripts.deploy_verify import job_summary  # noqa: E402


def test_job_summary_formats():
    full = json.dumps({"job": "daily", "ok": True, "summary": "2026-12-04→2026-12-04 行情 5288"}, ensure_ascii=False)
    assert job_summary(full).startswith("2026-12-04→")
    cut = full[:-6]                                      # 截断在 300 字时 JSON 解析不了
    assert job_summary(cut).startswith("2026-12-04→")
    assert job_summary("2026-12-04→2026-12-04 老格式纯文本").startswith("2026-12-04→")
    assert job_summary("") == ""


def test_daily_day_before_and_after_1530():
    from datetime import datetime

    from scripts.deploy_verify import daily_day

    assert daily_day(datetime(2026, 12, 15, 1, 7)) == "2026-12-14"    # 美西 12/14 09:07 跑
    assert daily_day(datetime(2026, 12, 14, 15, 29)) == "2026-12-13"
    assert daily_day(datetime(2026, 12, 14, 17, 0)) == "2026-12-14"


def test_last_open_day_skips_weekend(monkeypatch):
    import services.trade_calendar as tc
    from scripts.deploy_verify import last_open_day

    monkeypatch.setattr(tc, "_open_dates", {"2026-12-11", "2026-12-14"})
    assert last_open_day("2026-12-13") == "2026-12-11"
    assert last_open_day("2026-12-14") == "2026-12-14"
