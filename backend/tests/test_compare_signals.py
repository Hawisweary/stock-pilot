"""交易信号只读对比(scripts/compare_signals.py)。复用 test_compare_scorers 的临时 LMDB / SQLite。"""
from __future__ import annotations

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

pytest.importorskip("arcticdb")

import scripts.compare_signals as sg  # noqa: E402
from test_compare_scorers import DAYS, env  # noqa: E402,F401  (fixture)


def test_compare_signals_flags_fake_crash(env):  # noqa: F811
    lib, real = env
    before = os.path.getmtime(real)
    r = sg.run(DAYS[62].strftime("%Y-%m-%d"), top=5, days=200, real=real, lib=lib, strategies=["turtle"])
    assert os.path.getmtime(real) == before                         # 真实库没被写
    assert "turtle" in r["strategies"]
    m = r["momentum_crash"]
    # 000001 第 60 天 10 送 10(对比日取第 62 天,5 日跌幅跨过除权):SQLite 原始价腰斩 → 被判"动量崩溃";ArcticDB 前复权连续,不判
    assert "000001" in m["only_sqlite"] and "000001" not in m["only_arctic"]
