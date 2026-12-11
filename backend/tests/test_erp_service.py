"""D29.9 ERP 展示服务:标签阈值、摘要、按天文件缓存、一边失败不影响另一边。"""
import numpy as np
import pandas as pd

from services import erp_service as es


def test_label_and_summary():
    assert es._label(0.1) == "偏贵" and es._label(0.5) == "中性" and es._label(0.9) == "偏便宜" and es._label(None) is None
    idx = pd.date_range("2010-01-01", periods=4000, freq="B")
    erp = pd.Series(np.linspace(0.05, 0.01, len(idx)), index=idx)       # 一路下降 → 最新值分位最低
    pct = es.rolling_pct(erp, 2440, 750)
    s = es.summarize(erp, pct, {"name": "x"})
    assert s["label"] == "偏贵" and s["pct_10y"] == 0.0 and s["name"] == "x"
    assert 115 <= len(s["series"]) <= 121 and s["series"][-1]["erp_pct"] == s["erp_pct"]


def test_cache_and_partial_failure(monkeypatch, tmp_path):
    calls = {"n": 0}

    def cn():
        calls["n"] += 1
        return {"erp_pct": 5.0}

    monkeypatch.setattr(es, "CACHE_PATH", str(tmp_path / "erp.json"))
    monkeypatch.setattr(es, "compute_cn", cn)
    monkeypatch.setattr(es, "compute_us", lambda: (_ for _ in ()).throw(RuntimeError("no file")))
    a = es.get_erp()
    b = es.get_erp()
    assert calls["n"] == 1 and a == b                                     # 当天第二次走缓存
    assert a["cn"]["erp_pct"] == 5.0 and "no file" in a["us"]["error"]
    es.get_erp(force=True)
    assert calls["n"] == 2
