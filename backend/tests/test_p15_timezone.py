"""P15 第二批:进程时区统一为北京时间。

主机在美西,以前裸 date.today() 在北京 15:30 的每日任务里拿到的是北京的昨天
(行情同步结束日、行情就绪检查、模拟盘信号日/执行日都晚一天)。
config 被 import 时把进程 TZ 设为 Asia/Shanghai。用子进程测,不污染当前测试进程。
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]

pytestmark = pytest.mark.skipif(not hasattr(time, "tzset"), reason="需要 time.tzset(Unix)")

_PROBE = r"""
import json, sqlite3, time
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo
import config
now_cn = datetime.now(ZoneInfo("Asia/Shanghai"))
print(json.dumps({
    "tz_env": __import__("os").environ.get("TZ"),
    "offset": time.strftime("%z"),
    "today": date.today().isoformat(),
    "today_cn": now_cn.date().isoformat(),
    "sqlite_local": sqlite3.connect(":memory:").execute("SELECT date('now','localtime')").fetchone()[0],
    "child_offset": __import__("subprocess").run(
        [__import__("sys").executable, "-c", "import time; print(time.strftime('%z'))"],
        capture_output=True, text=True).stdout.strip(),
}))
"""


def _run(extra_env: dict) -> dict:
    import json

    env = {k: v for k, v in os.environ.items() if k != "AFR_PROCESS_TZ"}
    env.update({"TZ": "America/Los_Angeles", **extra_env})
    out = subprocess.run(
        [sys.executable, "-c", _PROBE], cwd=BACKEND, env=env, capture_output=True, text=True, timeout=60,
    )
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


def test_import_config_switches_process_to_beijing_time():
    r = _run({})
    assert r["tz_env"] == "Asia/Shanghai"
    assert r["offset"] == "+0800"
    assert r["today"] == r["today_cn"]  # 美西主机上 date.today() 也是北京日期
    assert r["sqlite_local"] == r["today_cn"]  # SQLite 'localtime' 同样跟着变
    assert r["child_offset"] == "+0800"  # 后端拉起的子进程(调度作业、脚本)继承


def test_process_tz_can_be_disabled():
    r = _run({"AFR_PROCESS_TZ": ""})
    assert r["tz_env"] == "America/Los_Angeles"
    assert r["offset"] in ("-0800", "-0700")
