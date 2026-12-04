"""D7 每日双写:Tushare 日线 → 原始文件 → ArcticDB 追加。不联网(假接口)、临时目录、临时 LMDB。"""
from __future__ import annotations

import json
import os
import sys

import pandas as pd
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))

pytest.importorskip("arcticdb")

import arctic_daily_sync as sync  # noqa: E402
import stage3_download as d3  # noqa: E402
from services import arctic_store as st  # noqa: E402

DAYS = ["20261130", "20261201", "20261202", "20261203"]
CODES = [f"{i:06d}.SZ" for i in range(1, 21)]


def _daily(day, n=len(CODES)):
    return pd.DataFrame({"ts_code": CODES[:n], "trade_date": day, "open": 10.0, "high": 10.5, "low": 9.5,
                         "close": 10.2, "pre_close": 10.0, "change": 0.2, "pct_chg": 2.0, "vol": 100.0, "amount": 102.0})


def _adj(day, n=len(CODES)):
    return pd.DataFrame({"ts_code": CODES[:n], "trade_date": day, "adj_factor": 1.0})


def _basic(day, n=len(CODES)):
    return pd.DataFrame({"ts_code": CODES[:n], "trade_date": day, "close": 10.2, "turnover_rate": 1.5,
                         "turnover_rate_f": 2.0, "volume_ratio": 1.0, "pe": 20.0, "pe_ttm": 18.0, "pb": 2.0,
                         "ps": 3.0, "ps_ttm": 3.0, "dv_ratio": 1.0, "dv_ttm": 1.0, "total_share": 1e4,
                         "float_share": 8e3, "free_share": 6e3, "total_mv": 1e5, "circ_mv": 8e4})


class FakePro:
    """按 trade_date 返回;short 里的 (接口, 日期) 只返回一半行(模拟当天没发全)。"""

    def __init__(self, short=()):
        self.short, self.calls = set(short), []

    def _f(self, name, fn):
        def call(trade_date):
            self.calls.append((name, trade_date))
            n = len(CODES) // 2 if (name, trade_date) in self.short else len(CODES)
            return fn(trade_date, n)
        return call

    def __getattr__(self, name):
        return self._f(name, {"daily": _daily, "adj_factor": _adj, "daily_basic": _basic}[name])


@pytest.fixture
def env(tmp_path, monkeypatch):
    staging = tmp_path / "staging"
    for name, fn in (("daily", _daily), ("adj_factor", _adj), ("daily_basic", _basic)):
        (staging / name).mkdir(parents=True)
        for d in DAYS[:2]:
            fn(d).to_parquet(staging / name / f"{d}.parquet")
    cal = pd.DataFrame({"exchange": "SSE", "cal_date": ["20261128", "20261129"] + DAYS,
                        "is_open": [0, 0, 1, 1, 1, 1]})
    cal.to_parquet(staging / "trade_cal.parquet")
    uri = f"lmdb://{tmp_path / 'arctic'}?map_size=1GB"
    lib = st.get_library(st.LIB_CN, uri=uri)
    # 库里先有前两天(像主机 12/3 导入后的状态)
    for name, conv, fn in ((st.DAILY, st.from_tushare_daily, _daily), (st.ADJ, st.from_tushare_adj, _adj),
                           (st.BASIC, st.from_tushare_basic, _basic)):
        with st.writer_lock(name, uri=uri):
            st.write_days(name, conv(pd.concat([fn(d) for d in DAYS[:2]])), lib)
    monkeypatch.setattr(d3, "download_static", lambda pro, out, end, respect: {})
    monkeypatch.setattr(d3, "time", __import__("time"))
    return staging, uri, lib


def _run(staging, uri, pro, monkeypatch, capsys, *extra):
    import services.tushare_adapter as ta

    monkeypatch.setattr(ta, "_pro", lambda: pro)
    monkeypatch.setattr(d3, "call", lambda fn, respect, **kw: fn(**kw))
    rc = sync.main(["--staging", str(staging), "--uri", uri, "--end", DAYS[-1], *extra])
    return rc, json.loads(capsys.readouterr().out.strip().splitlines()[-1])


def test_appends_new_days_and_rerun_is_noop(env, monkeypatch, capsys):
    staging, uri, lib = env
    pro = FakePro()
    rc, s = _run(staging, uri, pro, monkeypatch, capsys)
    assert rc == 0 and s["last"] == {"daily": "2026-12-03", "adj_factor": "2026-12-03", "daily_basic": "2026-12-03"}
    assert s["imported"]["daily"]["appended"] == 2 and s["downloaded"]["daily"] == 2
    assert {d for _, d in pro.calls} == {"20261202", "20261203"}          # 已有的文件不再请求
    import arcticdb as adb  # 脚本合并数据段时清掉了旧版本,这里用新句柄读

    assert len(adb.Arctic(uri)[st.LIB_CN].read(st.DAILY).data) == 4 * len(CODES)

    pro2 = FakePro()
    rc, s = _run(staging, uri, pro2, monkeypatch, capsys)
    assert rc == 0 and pro2.calls == [] and s["imported"]["daily"]["written_days"] == 0


def test_short_day_not_written_then_filled_later(env, monkeypatch, capsys):
    staging, uri, lib = env
    rc, s = _run(staging, uri, FakePro(short={("daily_basic", "20261203")}), monkeypatch, capsys)
    assert s["short"] == {"daily_basic": ["20261203:10/20"]}
    assert not (staging / "daily_basic" / "20261203.parquet").exists()     # 没发全:不落文件
    assert s["last"]["daily_basic"] == "2026-12-02" and s["last"]["daily"] == "2026-12-03"
    rc, s = _run(staging, uri, FakePro(), monkeypatch, capsys)              # 第二天补上
    assert s["last"]["daily_basic"] == "2026-12-03" and s["imported"]["daily_basic"]["appended"] == 1


def test_dry_run_and_missing_dir(env, monkeypatch, capsys, tmp_path):
    staging, uri, lib = env
    rc, s = _run(staging, uri, FakePro(), monkeypatch, capsys, "--dry-run")
    assert rc == 0 and s["todo"]["daily"] == ["20261202", "20261203"]
    rc = sync.main(["--uri", f"lmdb://{tmp_path / 'nope'}?map_size=1GB", "--end", DAYS[-1]])
    assert rc == 0 and "skipped" in capsys.readouterr().out


def test_scheduler_summary(monkeypatch):
    import subprocess
    import types

    from services import scheduler

    out = {"last": {"daily": "2026-12-03"}, "short": {"daily_basic": ["20261203:10/20"]}}
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: types.SimpleNamespace(
        returncode=0, stdout="日志\n" + json.dumps(out), stderr=""))
    assert scheduler._arctic_daily_sync() == "至2026-12-03,没发全{'daily_basic': 1}"
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: types.SimpleNamespace(
        returncode=0, stdout=json.dumps({"skipped": "x"}), stderr=""))
    assert scheduler._arctic_daily_sync() == "跳过:没有库"
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: types.SimpleNamespace(returncode=1, stdout="", stderr="boom"))
    with pytest.raises(RuntimeError):
        scheduler._arctic_daily_sync()
