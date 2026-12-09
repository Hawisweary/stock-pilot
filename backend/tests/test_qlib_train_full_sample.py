"""非 walk-forward 路径(5 日 / 60 日)用全部样本训练,不再丢掉最新 15%。"""
import os
import sqlite3
import sys

import numpy as np
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import workers.qlib_train_worker as w


def test_lightgbm_train_uses_all_samples(tmp_path, monkeypatch):
    db = tmp_path / "m.db"
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE stocks (id INTEGER PRIMARY KEY, code TEXT, is_active INTEGER)")
    c.commit()
    c.close()
    n, k = 200, len(w.feature_names_for(5))
    rng = np.random.default_rng(0)
    X = rng.normal(size=(n, k)).tolist()
    y = rng.normal(size=n).tolist()
    monkeypatch.setattr(w, "_load_quote_panel", lambda p: ({}, {}, ["2026-12-08"]))
    monkeypatch.setattr(w.MlFeatureContext, "load", classmethod(lambda cls, conn, dates: None))
    monkeypatch.setattr(w, "_build_training_panel", lambda *a, **kw: (X, y, "2026-12-08"))
    monkeypatch.setattr(w, "_predict_latest", lambda *a, **kw: [])

    seen = {}
    try:
        import lightgbm as lgb
    except (ImportError, OSError) as e:  # 主机没装 libomp 时 lightgbm 加载不了(12/9),那里也训练不了这两个模型
        pytest.skip(f"lightgbm 加载不了:{str(e)[:80]}")

    real = lgb.Dataset

    def spy(data, *a, **kw):
        seen["rows"] = len(data)
        return real(data, *a, **kw)

    monkeypatch.setattr(lgb, "Dataset", spy)
    r = w._lightgbm_train(str(db), train_days=120, forward_days=5)
    assert r["status"] == "done" and r["train_samples"] == n
    assert seen["rows"] == n
