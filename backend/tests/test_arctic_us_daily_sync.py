"""美股每日追加进 ArcticDB(scripts/arctic_us_daily_sync.py)。不联网(假 yfinance),临时 LMDB。"""
from __future__ import annotations

import os
import sys

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

pytest.importorskip("arcticdb")

import scripts.arctic_us_daily_sync as us  # noqa: E402
from services import arctic_store as st  # noqa: E402

OLD = pd.bdate_range("2026-11-23", periods=5)            # 库里已有到 11-27
NEW = pd.bdate_range("2026-11-30", periods=3)             # 11-30、12-01、12-02


def _lib(tmp_path):
    uri = f"lmdb://{tmp_path / 'arctic'}?map_size=1GB"
    lib = st.get_library(st.LIB_US, uri=uri)
    rows, adj = [], []
    for inst, px in (("AAA", 100.0), ("BRK.B", 400.0)):
        for i, d in enumerate(OLD):
            rows.append(((d, inst), [px, px, px, px, 1e6, 0.0, 1.0]))
            adj.append(((d, inst), [2.0, px * 2, "yf:x"]))
    idx = pd.MultiIndex.from_tuples([k for k, _ in rows], names=st.INDEX)
    lib.write(st.DAILY, pd.DataFrame([v for _, v in rows], index=idx, columns=us.COLS).astype("float64").sort_index())
    aidx = pd.MultiIndex.from_tuples([k for k, _ in adj], names=st.INDEX)
    lib.write(st.ADJ, pd.DataFrame([v for _, v in adj], index=aidx, columns=["adj_factor", "adj_src", "src"]).sort_index())
    lib.write(us.UNIVERSE, pd.DataFrame({"instrument": ["AAA", "BRK.B", "OLDCO"], "member_ticker": ["AAA", "BRK.B", "OLDCO"],
                                          "start": ["2016-01-04"] * 3, "end": ["", "", "2020-01-01"]}))
    return uri, lib


def _yf(include_brk_last=True):
    days = list(OLD[-2:]) + list(NEW)
    frames = {}
    # AAA:12-01 除息 1 美元;12-02 2:1 拆股(yfinance 把拆股前的价 / 量按拆股调整过)
    aaa = pd.DataFrame({"Open": [100, 100, 100, 101, 51], "High": [100, 100, 100, 101, 51], "Low": [100, 100, 100, 101, 51],
                        "Close": [100, 100, 100, 101, 51], "Adj Close": [1, 1, 1, 1, 1], "Volume": [1e6] * 5,
                        "Dividends": [0, 0, 0, 1.0, 0], "Stock Splits": [0, 0, 0, 0, 2.0]}, index=days, dtype="float64")
    aaa.loc[days[:4], ["Open", "High", "Low", "Close"]] /= 2          # 拆股前按拆股调整
    aaa.loc[days[:4], "Volume"] *= 2
    aaa.loc[days[:4], "Dividends"] /= 2
    frames["AAA"] = aaa
    brk = pd.DataFrame({c: [400.0] * 5 for c in ("Open", "High", "Low", "Close", "Adj Close")}, index=days)
    brk["Volume"], brk["Dividends"], brk["Stock Splits"] = 1e5, 0.0, 0.0
    if not include_brk_last:
        brk = brk.iloc[:-1]
    frames["BRK-B"] = brk
    return pd.concat(frames, axis=1)


def test_append_restores_raw_and_chains_factor(tmp_path):
    uri, lib = _lib(tmp_path)
    seen = {}
    r = us.update(lib, uri=uri, download=lambda t, s: seen.setdefault("t", t) and _yf())
    assert sorted(seen["t"]) == ["AAA", "BRK-B"]                             # 只拉在册的;BRK.B → BRK-B
    assert r["appended_days"] == 3 and r["days"] == ["2026-11-30", "2026-12-01", "2026-12-02"]
    d = lib.read(st.DAILY).data.xs("AAA", level="ts_code")
    assert d.loc["2026-12-01", "close"] == pytest.approx(101.0)               # 还原成当时的原始价
    assert d.loc["2026-12-01", "dividend"] == pytest.approx(1.0)
    assert d.loc["2026-12-02", "close"] == pytest.approx(51.0) and d.loc["2026-12-02", "split"] == 2.0
    f = lib.read(st.ADJ).data.xs("AAA", level="ts_code")["adj_factor"]
    assert f.loc["2026-11-30"] == pytest.approx(2.0)
    assert f.loc["2026-12-01"] == pytest.approx(2.0 * 100 / 99)               # 除息:前收 / (前收 − 分红)
    assert f.loc["2026-12-02"] == pytest.approx(2.0 * 100 / 99 * 2)           # 拆股
    hfq = (d["close"] * f).loc["2026-12-01":]
    assert abs(hfq.iloc[1] / hfq.iloc[0] - 51 * 2 / 101) < 1e-9               # 后复权连续(收益只来自价格变化)
    assert us.update(lib, uri=uri, download=lambda t, s: _yf())["appended_days"] == 0   # 再跑不重复


def test_incomplete_last_day_held_back(tmp_path):
    uri, lib = _lib(tmp_path)
    r = us.update(lib, uri=uri, download=lambda t, s: _yf(include_brk_last=False))
    assert r["days"] == ["2026-11-30", "2026-12-01"] and r["short"] == {"2026-12-02": 1}   # 12-02 只有 1/2 只
    assert st.last_date(st.DAILY, lib) == pd.Timestamp("2026-12-01")


def test_main_skips_without_lmdb(tmp_path, capsys):
    assert us.main(["--uri", f"lmdb://{tmp_path / 'nope'}"]) == 0
    assert "skipped" in capsys.readouterr().out


def test_retry_only_missing_then_append(tmp_path):
    """第一轮被限流(一只都没拿到)→ 等一下只重拉没拿到的 → 追加;摘要报下载到几只、试了几次。"""
    uri, lib = _lib(tmp_path)
    calls, waits = [], []

    def dl(t, s):
        calls.append(sorted(t))
        if len(calls) == 1:
            return pd.DataFrame()
        full = _yf()
        return full[[c for c in full.columns if c[0] in t]]

    r = us.update(lib, uri=uri, download=dl, sleep=waits.append)
    assert calls == [["AAA", "BRK-B"], ["AAA", "BRK-B"]] and waits == [us.RETRY_WAIT]
    assert r["fetched"] == 2 and r["attempts"] == 2 and "error" not in r and r["appended_days"] == 3


def test_partial_fetch_retries_missing_only(tmp_path):
    uri, lib = _lib(tmp_path)
    calls = []

    def dl(t, s):
        calls.append(sorted(t))
        full = _yf()
        keep = ["AAA"] if len(calls) == 1 else t
        return full[[c for c in full.columns if c[0] in keep]]

    r = us.update(lib, uri=uri, download=dl, sleep=lambda s: None)
    assert calls == [["AAA", "BRK-B"], ["BRK-B"]] and r["fetched"] == 2 and r["appended_days"] == 3


def test_still_empty_after_retries_reports_error(tmp_path, monkeypatch, capsys):
    uri, lib = _lib(tmp_path)
    n = []
    r = us.update(lib, uri=uri, download=lambda t, s: n.append(1) or pd.DataFrame(), sleep=lambda s: None)
    assert len(n) == us.RETRIES + 1 and r["fetched"] == 0 and r["appended_days"] == 0 and "限流" in r["error"]
    assert st.last_date(st.DAILY, lib) == OLD[-1]
    monkeypatch.setattr(us, "yf_download", lambda t, s: (_ for _ in ()).throw(RuntimeError("rate limited")))
    monkeypatch.setattr(us.time, "sleep", lambda s: None)
    assert us.main(["--uri", uri]) == 2                                    # 退出码 2 → 美股任务记 partial
    cap = capsys.readouterr()
    assert "只下载到 0/2" in cap.err
    assert '"yf_errors": ["RuntimeError: rate limited"]' in cap.out


def test_yfinance_log_errors_sampled(tmp_path):
    import logging
    uri, lib = _lib(tmp_path)

    def dl(t, s):
        logging.getLogger("yfinance").error("YFRateLimitError('Too Many Requests. Rate limited.')")
        return pd.DataFrame()

    r = us.update(lib, uri=uri, download=dl, sleep=lambda s: None)
    assert r["yf_errors"] == ["YFRateLimitError('Too Many Requests. Rate limited.')"]


def test_same_day_split_and_dividend_is_flagged(tmp_path):
    """公司分拆那天 yfinance 可能把同一件事既记拆股又记分红:照常追加,但报出来让人核对。"""
    uri, lib = _lib(tmp_path)
    y = _yf()
    assert "check_events" not in us.update(lib, uri=uri, download=lambda t, s: _yf(), dry_run=True)
    y.loc[NEW[-1], ("AAA", "Dividends")] = 5.0
    r = us.update(lib, uri=uri, download=lambda t, s: y)
    assert r["appended_days"] == 3 and len(r["check_events"]) == 1 and r["check_events"][0].startswith("AAA 2026-12-02")
