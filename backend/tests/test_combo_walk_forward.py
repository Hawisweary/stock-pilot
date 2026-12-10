"""因子组合逐日滚动定权:某天的权重只用那天之前标签已实现的 IC(无前视),历史不够不写值。"""
from __future__ import annotations

import json
import sqlite3

import numpy as np
import pandas as pd
import pytest

from services import factor_oos as fo

CAL = [f"d{i:03d}" for i in range(120)]


def _ics(seed=0):
    rng = np.random.default_rng(seed)
    return {"A": pd.Series(0.05 + 0.02 * rng.standard_normal(120), index=CAL),
            "B": pd.Series(-0.03 + 0.02 * rng.standard_normal(120), index=CAL)}


@pytest.mark.parametrize("method", ["ic_ir", "rolling_optimal"])
def test_no_lookahead(method):
    ic = _ics()
    w = fo.walk_forward_weights(ic, CAL, method, forward_days=5, lag=1, min_obs=20)
    i, gap = 80, 6
    ic2 = {k: v.copy() for k, v in ic.items()}
    for v in ic2.values():
        v.iloc[i - gap + 1:] = 9.9                      # 改掉"那天还看不到"的 IC
    w2 = fo.walk_forward_weights(ic2, CAL, method, forward_days=5, lag=1, min_obs=20)
    assert np.allclose(w.loc[CAL[i]], w2.loc[CAL[i]])
    assert not np.allclose(w.loc[CAL[i + 1]], w2.loc[CAL[i + 1]])   # 再往后一天就能看到了


def test_warmup_and_sign():
    w = fo.walk_forward_weights(_ics(), CAL, "ic_ir", forward_days=5, lag=1, min_obs=20)
    first = w.dropna().index[0]
    assert CAL.index(first) == 19 + 6                    # 第 20 个 IC + 标签期 6 天之后才有权重
    row = w.loc[CAL[-1]]
    assert row["A"] > 0 and row["B"] < 0 and abs(row.abs().sum() - 1) < 1e-9


def test_materialize_walk_forward(tmp_path, monkeypatch):
    import config
    import services.factor_combinations as fc

    db = str(tmp_path / "c.db")
    monkeypatch.setattr(config, "DB_PATH", db)
    monkeypatch.setattr(fc, "DB_PATH", db)
    monkeypatch.setattr(fc, "FACTOR_MERGE_ENABLED", True)
    monkeypatch.setattr(fc, "init_factor_store", lambda: None)
    rng = np.random.default_rng(3)
    dates = pd.bdate_range("2026-01-01", periods=100).strftime("%Y-%m-%d").tolist()
    codes = [f"{600000 + i}" for i in range(40)]
    fwd = pd.DataFrame(rng.standard_normal((100, 40)), index=dates, columns=codes)
    a = fwd + rng.standard_normal((100, 40)) * 2
    b = -fwd + rng.standard_normal((100, 40)) * 2
    monkeypatch.setattr("services.factor_oos.factor_panels", lambda ids, fd, max_dates=None: ({"F010": a, "F011": b}, fwd))
    c = sqlite3.connect(db)
    c.executescript("""
        CREATE TABLE stocks (id INTEGER PRIMARY KEY, code TEXT, name TEXT, is_active INTEGER DEFAULT 1);
        CREATE TABLE factor_registry (factor_id TEXT PRIMARY KEY, name TEXT, category TEXT, formula TEXT);
        CREATE TABLE factor_values (stock_id INTEGER, date TEXT, factor_id TEXT, value REAL, rank INTEGER,
                                    PRIMARY KEY (stock_id, date, factor_id));
    """)
    for i, code in enumerate(codes, 1):
        c.execute("INSERT INTO stocks VALUES (?,?,?,1)", (i, code, code))
        for d in dates:
            c.execute("INSERT INTO factor_values VALUES (?,?,?,?,NULL)", (i, d, "F010", float(a.at[d, code])))
            c.execute("INSERT INTO factor_values VALUES (?,?,?,?,NULL)", (i, d, "F011", float(b.at[d, code])))
    c.commit()
    c.close()
    monkeypatch.setattr(fc, "analyze_factor_id", lambda *a, **k: pytest.fail("不该再用整段 IC 定一套权重"))
    r = fc.create_combination("wf", ["F010", "F011"], weight_method="ic_ir", materialize=True)
    m = r["materialize"]
    assert m["weights_mode"] == "walk_forward" and m["walk_forward"]["label_gap_days"] == 21
    assert m["walk_forward"]["skipped_dates_no_history"] == 19 + 21     # 前 40 天没有足够历史,不写值
    assert m["weights"]["F010"] > 0 and m["weights"]["F011"] < 0        # 负 IC 的因子反向用
    assert m["history_ic"]["mean_ic"] > 0.2
    c = sqlite3.connect(db)
    got = [d for (d,) in c.execute("SELECT DISTINCT date FROM factor_values WHERE factor_id=? ORDER BY date",
                                    (m["output_factor_id"],))]
    assert got[0] == dates[40] and len(got) == 60
    f = json.loads(c.execute("SELECT formula FROM factor_registry WHERE factor_id=?",
                             (m["output_factor_id"],)).fetchone()[0])
    assert f["weights_mode"] == "walk_forward"
