"""P16 改法 4–5:因子挖掘按时间切段、挑选段定名次、检验段报告、记全部候选;合成截面标准化 + 带符号权重只用检验段之前的数据。"""
from __future__ import annotations

import json
import sqlite3

import numpy as np
import pandas as pd
import pytest

from services import factor_oos as fo


def _panel(n_days=500, n_codes=120, seed=0, signal=None):
    """随机游走价格(没有任何可预测性);signal 给定时让未来收益和它相关。"""
    rng = np.random.default_rng(seed)
    dates = pd.bdate_range("2023-01-02", periods=n_days).strftime("%Y-%m-%d")
    codes = [f"{600000 + i}" for i in range(n_codes)]
    r = rng.standard_normal((n_days, n_codes)) * 0.02
    px = pd.DataFrame(10 * np.exp(np.cumsum(r, axis=0)), index=dates, columns=codes)
    vol = pd.DataFrame(rng.uniform(1e5, 2e5, (n_days, n_codes)), index=dates, columns=codes)
    return {"adj_close": px, "close": px, "high": px * 1.01, "low": px * 0.99, "volume": vol}


def test_split_dates_gap():
    d = [f"d{i:03d}" for i in range(100)]
    sel, test = fo.split_dates(d, forward_days=20, test_frac=0.3, lag=1)
    assert len(test) == 30 and test[0] == "d070"
    assert sel[-1] == "d048"                       # 中间空 21 天:挑选段标签不跨进检验段
    assert fo.split_dates(d[:30], 20, 0.3, 1) == (d[:30], [])


def test_expected_max_t_and_deflate():
    assert fo.expected_max_t(1) == 0
    assert 1.9 < fo.expected_max_t(30) < 2.2 and fo.expected_max_t(1000) > fo.expected_max_t(30)
    d = fo.deflate(2.8, [0.1, -0.5, 1.0, 2.8, -1.2] * 6)
    assert d["n_trials"] == 30 and d["t_minus_expected_max"] == pytest.approx(2.8 - d["expected_max_t_null"], abs=0.01)
    assert 0 <= d["dsr_ref"] <= 1


def test_combine_standardizes_scale():
    rng = np.random.default_rng(1)
    idx, cols = ["a", "b"], list("vwxyz")
    small = pd.DataFrame(rng.standard_normal((2, 5)), index=idx, columns=cols)
    big = pd.DataFrame(rng.standard_normal((2, 5)) * 100 + 50, index=idx, columns=cols)
    c = fo.combine({"s": small, "b": big}, {"s": 0.5, "b": 0.5})
    # 标准化后两者贡献相当:合成和各自 z 的平均一致
    exp = (fo.zscore_cs(small) + fo.zscore_cs(big)) / 2
    assert np.allclose(c.values, exp.values)


def test_ic_ir_weights_signed_and_oos():
    rng = np.random.default_rng(2)
    dates = [f"2026-{m:02d}-{d:02d}" for m in range(1, 13) for d in range(1, 29)][:300]
    codes = [f"c{i}" for i in range(80)]
    fwd = pd.DataFrame(rng.standard_normal((300, 80)), index=dates, columns=codes)
    good = fwd + rng.standard_normal((300, 80)) * 3        # 正 IC
    bad = -fwd + rng.standard_normal((300, 80)) * 3        # 负 IC
    noise = pd.DataFrame(rng.standard_normal((300, 80)), index=dates, columns=codes)
    o = fo.ic_ir_weights_oos(["g", "b", "n"], forward_days=5, panels={"g": good, "b": bad, "n": noise}, fwd=fwd)
    w = o["weights"]
    assert w["g"] > 0 and w["b"] < 0 and abs(w["n"]) < min(abs(w["g"]), abs(w["b"]))   # 负向因子反向用
    assert o["fit_end"] < o["test_start"]
    assert o["test"]["ic_ir"]["mean_ic"] > o["test"]["equal"]["mean_ic"]                # 等权时 g、b 互相抵消
    assert abs(sum(abs(v) for v in w.values()) - 1) < 1e-3


def test_ref_delta_look_backward():
    from services.factor_expression import _eval_node, _parse_ts_formula

    ctx = {"adj_close": [1.0, 2, 3, 4, 5, 6]}
    assert _eval_node(_parse_ts_formula("Delta($adj_close, 1)"), ctx)[-1] == 1.0     # 以前恒为 0
    assert _eval_node(_parse_ts_formula("Ref($adj_close, 2)"), ctx) == [1, 1, 1, 2, 3, 4]


def test_eval_panel_matches_semantics():
    from services.factor_gp import eval_panel

    p = _panel(n_days=30, n_codes=3)
    d = eval_panel("Delta($adj_close, 5)", p)
    assert np.allclose(d.iloc[10], (p["adj_close"].iloc[10] - p["adj_close"].iloc[5]))
    r = eval_panel("Rank(Delta($adj_close, 1))", p)
    assert r.iloc[-1].between(0, 1).all()


def test_gp_random_prices_not_significant_on_test(tmp_path, monkeypatch):
    """全是随机游走:挑选段最好的那个可能看着显著,检验段不该显著;全部候选都记下来,不注册落选者。"""
    import services.factor_gp as fg

    db = str(tmp_path / "gp.db")
    monkeypatch.setattr(fg, "DB_PATH", db)
    r = fg.run_gp_search(population=12, generations=8, forward_days=5, seed=3, register=False,
                         panel=_panel(n_days=500, seed=5))
    assert "error" not in r, r
    assert r["report"]["select"]["end"] < r["report"]["test"]["start"]
    assert len(r["winners"]) == 3 and r["n_trials"] >= 20
    assert not any(w["test_significant_bonferroni"] for w in r["winners"])
    assert sum(w["test_significant"] for w in r["winners"]) <= 1
    c = sqlite3.connect(db)
    rep = json.loads(c.execute("SELECT report_json FROM factor_gp_run_details WHERE run_id=?",
                               (r["run_id"],)).fetchone()[0])
    assert len(rep["trials"]) == r["n_trials"]                       # 落选的也记下了
    runs = fg.list_gp_runs()
    assert runs[0]["n_trials"] == r["n_trials"] and "trials" not in runs[0]["report"]


def test_gp_finds_planted_signal(tmp_path, monkeypatch):
    """反转信号确实存在时(未来 5 日收益和过去 5 日涨幅负相关),检验段应显著。"""
    import services.factor_gp as fg

    p = _panel(n_days=600, n_codes=150, seed=9)
    rng = np.random.default_rng(4)
    n, k = p["adj_close"].shape
    r = np.zeros((n, k))
    for t in range(n):                                     # r_t = −0.1 × 过去 5 日收益和 + 噪声(短期反转)
        r[t] = -0.1 * r[max(0, t - 5):t].sum(axis=0) + rng.standard_normal(k) * 0.02
    px2 = pd.DataFrame(10 * np.exp(np.cumsum(r, axis=0)), index=p["adj_close"].index, columns=p["adj_close"].columns)
    p = {**p, "adj_close": px2, "close": px2, "high": px2 * 1.01, "low": px2 * 0.99}
    monkeypatch.setattr(fg, "DB_PATH", str(tmp_path / "gp.db"))
    r = fg.run_gp_search(population=12, generations=8, forward_days=5, seed=1, register=False, log=False, panel=p)
    best = r["winners"][0]
    assert best["formula_used"].startswith("-(") and best["test_significant"]          # 反向用、检验段显著


def test_merge_write_standardized(tmp_path, monkeypatch):
    import services.factor_merge as fm

    db = str(tmp_path / "m.db")
    c = sqlite3.connect(db)
    c.executescript("""
        CREATE TABLE factor_registry (id INTEGER PRIMARY KEY AUTOINCREMENT, factor_id TEXT UNIQUE,
                                      name TEXT, category TEXT, formula TEXT);
        CREATE TABLE factor_values (stock_id INTEGER, date TEXT, factor_id TEXT, value REAL, rank INTEGER,
                                    PRIMARY KEY (stock_id, date, factor_id));
        CREATE TABLE stocks (id INTEGER PRIMARY KEY, code TEXT, is_active INTEGER);
    """)
    for sid in (1, 2, 3):
        c.execute("INSERT INTO stocks VALUES (?,?,1)", (sid, f"00000{sid}"))
        # A 小量纲正序,B 大量纲倒序:等权标准化后应全为 0;以前直接加原始值会被 B 主导
        c.execute("INSERT INTO factor_values VALUES (?,?,?,?,NULL)", (sid, "2026-12-08", "F010", float(sid)))
        c.execute("INSERT INTO factor_values VALUES (?,?,?,?,NULL)", (sid, "2026-12-08", "F012", 100.0 - 30 * sid))
    c.commit()
    c.close()
    monkeypatch.setattr(fm, "FACTOR_MERGE_ENABLED", True)
    monkeypatch.setattr(fm, "_check_sample", lambda ids: None)
    monkeypatch.setattr(fm, "init_factor_store", lambda: sqlite3.connect(db))
    r = fm.merge_factors_equal(["F010", "F012"], "x")
    vals = [v for (v,) in sqlite3.connect(db).execute(
        "SELECT value FROM factor_values WHERE factor_id=?", (r["factor_id"],))]
    assert len(vals) == 3 and np.allclose(vals, 0)


def test_gp_winner_history_only_from_test_start(tmp_path, monkeypatch):
    """write_signal_history 只写 start 起的日子,代码映射到 stock_id,NaN 跳过。"""
    import sqlite3

    import config
    import services.factor_factory as ff
    import services.factor_gp as fg

    db = str(tmp_path / "h.db")
    monkeypatch.setattr(config, "DB_PATH", db)
    monkeypatch.setattr(ff, "DB_PATH", db)
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE stocks (id INTEGER PRIMARY KEY, code TEXT, name TEXT, is_active INTEGER DEFAULT 1)")
    c.executemany("INSERT INTO stocks VALUES (?,?,?,1)", [(1, "600000", "a"), (2, "600001", "b")])
    c.commit()
    c.close()
    idx = ["2026-01-02", "2026-01-05", "2026-01-06", "2026-01-07"]
    sig = pd.DataFrame({"600000": [1.0, 2.0, 3.0, np.nan], "600001": [4.0, 5.0, 6.0, 7.0], "999999": 1.0}, index=idx)
    r = fg.write_signal_history("E900", sig, "2026-01-05", commit_every=2)
    assert r == {"rows": 5, "start": "2026-01-05", "end": "2026-01-07", "dates": 3}
    c = sqlite3.connect(db)
    got = c.execute("SELECT stock_id, date, value FROM factor_values WHERE factor_id='E900' ORDER BY date, stock_id").fetchall()
    assert got[0] == (1, "2026-01-05", 2.0) and min(d for _, d, _ in got) == "2026-01-05" and len(got) == 5
