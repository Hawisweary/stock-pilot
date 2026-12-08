"""因子分析预热共享读取(P15):shared_loads 范围内前瞻收益 / 上市退市表各读一次、同一因子的值读一次,结果不变。不联网、不读真实库。"""
from __future__ import annotations

import os
import sys
from collections import Counter

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from services import ic_engine as ie  # noqa: E402

DATES = [f"2026-01-{d:02d}" for d in range(5, 15)]
CODES = [f"00000{i}" for i in range(1, 8)]


def _patch(monkeypatch, calls: Counter):
    def fwd(forward_days, lag=None):
        calls["fwd"] += 1
        return {c: {d: (i * 7 + j * 3) % 11 - 5.0 for j, d in enumerate(DATES)} for i, c in enumerate(CODES)}

    def rows(factor_id):
        calls[f"rows:{factor_id}"] += 1
        k = 1.0 if factor_id == "FA" else -1.0
        return [{"stock_id": i, "code": c, "date": d, "value": k * ((i * 5 + j) % 13)}
                for j, d in enumerate(DATES) for i, c in enumerate(CODES)]

    def life():
        calls["life"] += 1
        return {}

    monkeypatch.setattr(ie, "_load_price_forward_returns_uncached", fwd)
    monkeypatch.setattr(ie, "_load_factor_rows", rows)
    monkeypatch.setattr(ie, "_load_lifecycle_uncached", life)
    monkeypatch.setattr(ie, "_is_alive", lambda sid, dt, lc: True)


def test_shared_loads_reads_once_and_same_result(monkeypatch):
    calls: Counter = Counter()
    _patch(monkeypatch, calls)
    plain = [ie.build_factor_cross_sections(f, 20) for f in ("FA", "FA", "FB")]
    assert calls["fwd"] == 3 and calls["rows:FA"] == 2 and calls["life"] == 3

    calls.clear()
    with ie.shared_loads():
        shared = [ie.build_factor_cross_sections(f, 20) for f in ("FA", "FA", "FB")]
        with ie.shared_loads():  # 嵌套不清空外层
            ie.build_factor_cross_sections("FB", 20)
    assert shared == plain
    assert calls["fwd"] == 1 and calls["life"] == 1
    assert calls["rows:FA"] == 1 and calls["rows:FB"] == 1
    assert ie._SHARED is None                    # 出了范围恢复每次现读

    ie.build_factor_cross_sections("FA", 20)
    assert calls["rows:FA"] == 2 and calls["fwd"] == 2


def test_only_latest_factor_rows_kept(monkeypatch):
    calls: Counter = Counter()
    _patch(monkeypatch, calls)
    with ie.shared_loads():
        for f in ("FA", "FB", "FA"):
            ie.build_factor_cross_sections(f, 20)
        kept = [k for k in ie._SHARED if k == "factor_rows"]
        assert kept == ["factor_rows"] and ie._SHARED["factor_rows"][0][1] == "FA"
    assert calls["rows:FA"] == 2                 # 换过因子再回来要重读(只留最近一个)
