"""阶段 3 提前下载脚本:落盘、续传、空结果不落文件、避让窗口(不联网,假 Tushare)。"""
from __future__ import annotations

import os
import sys
from datetime import datetime

import pandas as pd
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import scripts.stage3_download as s3  # noqa: E402


class FakePro:
    def __init__(self, empty_days=()):
        self.calls = []
        self.empty_days = set(empty_days)

    def trade_cal(self, **kw):
        self.calls.append(("trade_cal", kw))
        return pd.DataFrame({"exchange": "SSE", "cal_date": ["20150101", "20150105", "20150106", "20150107"],
                             "is_open": [0, 1, 1, 1], "pretrade_date": ""})

    def stock_basic(self, **kw):
        self.calls.append(("stock_basic", kw))
        return pd.DataFrame({"ts_code": [f"00000{kw['list_status'] == 'D' and 9 or 1}.SZ"], "list_status": [kw["list_status"]]})

    def _day(self, name, trade_date):
        self.calls.append((name, trade_date))
        if trade_date in self.empty_days:
            return pd.DataFrame()
        return pd.DataFrame({"ts_code": ["000001.SZ", "600000.SH"], "trade_date": trade_date, "close": [1.0, 2.0]})

    def daily(self, trade_date):
        return self._day("daily", trade_date)

    def adj_factor(self, trade_date):
        return self._day("adj_factor", trade_date)

    def daily_basic(self, trade_date):
        return self._day("daily_basic", trade_date)


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch):
    import services.tushare_adapter as ta

    monkeypatch.setattr(ta, "_throttle", lambda: None)


def test_download_writes_files_and_resumes(tmp_path):
    pro = FakePro()
    s3.download_static(pro, tmp_path, "20150107", respect=False)
    days = s3.trading_days(tmp_path, "20150101", "20150107")
    assert days == ["20150105", "20150106", "20150107"]
    st = s3.download_daily(pro, tmp_path, days, respect=False)
    assert all(st[k]["written"] == 3 for k in s3.DAILY_SETS)
    assert len(pd.read_parquet(tmp_path / "daily" / "20150106.parquet")) == 2
    assert not list(tmp_path.rglob("*.tmp"))
    n_calls = len(pro.calls)
    st2 = s3.download_daily(pro, tmp_path, days, respect=False)  # 重跑:全部跳过,不再调接口
    assert all(st2[k]["skipped"] == 3 and st2[k]["written"] == 0 for k in s3.DAILY_SETS)
    assert len(pro.calls) == n_calls


def test_empty_result_not_written_and_retried_next_run(tmp_path):
    pro = FakePro(empty_days={"20150107"})
    s3.download_static(pro, tmp_path, "20150107", respect=False)
    days = s3.trading_days(tmp_path, "20150101", "20150107")
    st = s3.download_daily(pro, tmp_path, days, respect=False)
    assert st["daily"]["empty"] == ["20150107"]
    assert not (tmp_path / "daily" / "20150107.parquet").exists()
    pro.empty_days.clear()
    st2 = s3.download_daily(pro, tmp_path, days, respect=False)
    assert st2["daily"]["written"] == 1 and st2["daily"]["skipped"] == 2


def test_static_includes_delisted(tmp_path):
    pro = FakePro()
    r = s3.download_static(pro, tmp_path, "20150107", respect=False)
    assert set(r) == {"trade_cal", "stock_basic_L", "stock_basic_D", "stock_basic_P"}
    assert pd.read_parquet(tmp_path / "stock_basic_D.parquet")["list_status"].tolist() == ["D"]


@pytest.mark.parametrize("hm,paused", [
    ((1, 49), False), ((1, 50), True), ((3, 14), True), ((3, 15), False),
    ((9, 30), True), ((12, 0), False), ((15, 20), True), ((17, 44), True), ((17, 45), False), ((8, 0), True),
])
def test_pause_windows_beijing(hm, paused):
    assert s3._in_pause_window(datetime(2026, 12, 3, *hm, tzinfo=s3.CN)) is paused


def test_check_reports_missing(tmp_path, capsys):
    pro = FakePro(empty_days={"20150106"})
    s3.download_static(pro, tmp_path, "20150107", respect=False)
    s3.download_daily(pro, tmp_path, s3.trading_days(tmp_path, "20150101", "20150107"), respect=False)
    assert s3.check(tmp_path, "20150101", "20150107") == 0
    out = capsys.readouterr().out
    assert "daily: 2/3 天,缺 1" in out and "20150106" in out
