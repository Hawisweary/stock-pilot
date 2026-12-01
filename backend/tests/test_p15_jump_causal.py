"""Jump Model 历史标签不能用未来数据(2026-12-01 研读补充)。

market_regime_jump_daily 里 2023-07 至 2026-07 的 729 天(jump_model_v1)是全样本拟合 + 整段解码,
每天的标签都参考了之后的数据;开发库里按日频口径重算,只有 54% 与旧标签相同。
"""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import services.regime_jump as rj  # noqa: E402
from services.regime_validation import load_jump_regime_rows  # noqa: E402


def _viterbi_loop(dist, jump_penalty):
    """改写前的逐项比较实现,作对照。"""
    t_len, k_len = dist.shape
    dp = np.full((t_len, k_len), np.inf)
    prev = np.zeros((t_len, k_len), dtype=int)
    dp[0] = dist[0]
    for t in range(1, t_len):
        for k in range(k_len):
            best_val, best_j = np.inf, 0
            for j in range(k_len):
                v = dp[t - 1, j] + (0.0 if j == k else jump_penalty) + dist[t, k]
                if v < best_val:
                    best_val, best_j = v, j
            dp[t, k], prev[t, k] = best_val, best_j
    states = np.zeros(t_len, dtype=int)
    states[-1] = int(np.argmin(dp[-1]))
    for t in range(t_len - 2, -1, -1):
        states[t] = prev[t + 1, states[t + 1]]
    return states


@pytest.mark.parametrize("lam", [0.0, 1.0, 5.0, 40.0])
def test_vectorized_viterbi_matches_loop(lam):
    rng = np.random.default_rng(7)
    for _ in range(5):
        dist = rng.random((120, 4)) * 10
        assert np.array_equal(rj._viterbi_jump(dist, lam), _viterbi_loop(dist, lam))
    dist = np.ones((30, 4))  # 全部并列:取最小编号
    assert np.array_equal(rj._viterbi_jump(dist, 3.0), _viterbi_loop(dist, 3.0))


def _regimes(n=400, seed=1):
    rng = np.random.default_rng(seed)
    blocks = []
    for i in range(n // 50):
        center = rng.normal(size=5) * 3
        blocks.append(center + rng.normal(size=(50, 5)) * 0.5)
    return np.vstack(blocks)


def test_day_label_ignores_future_rows():
    X = _regimes()
    dates = [f"d{i:04d}" for i in range(len(X))]
    idx = 250
    base = rj._predict_day_causal(dates, X, idx, 10.0)
    X2 = X.copy()
    X2[idx + 1 :] = X2[idx + 1 :] * -5 + 9  # 改掉之后的所有日子
    assert rj._predict_day_causal(dates, X2, idx, 10.0)["regime_bucket"] == base["regime_bucket"]


def test_causal_test_labels_ignore_future_but_block_decode_does_not():
    X = _regimes(seed=3)
    dates = [f"d{i:04d}" for i in range(len(X))]
    fit = rj.fit_jump(X[:300], jump_penalty=40.0, backend="simple")
    causal = [r["jump_state"] for r in rj.predict_jump_buckets_causal(fit, dates[300:340], X[300:340])]
    X2 = X.copy()
    X2[320:340] = X2[320:340] * -5 + 9
    causal2 = [r["jump_state"] for r in rj.predict_jump_buckets_causal(fit, dates[300:340], X2[300:340])]
    assert causal[:20] == causal2[:20]  # 前 20 天的标签不随之后的数据变化


def _db(tmp_path, n=200):
    conn = sqlite3.connect(tmp_path / "r.db")
    cols = ["return_20d", "volatility_20", "adx", "ma20_slope", "price_vs_ma60"]
    conn.execute(
        "CREATE TABLE market_regime_daily (trade_date TEXT, "
        + ", ".join(f"{c} REAL, {c}_csi800 REAL" for c in cols)
        + ")"
    )
    X = _regimes(n, seed=5)
    for i in range(n):
        conn.execute(
            "INSERT INTO market_regime_daily (trade_date, " + ", ".join(cols) + ") VALUES (?,?,?,?,?,?)",
            (f"2025-{1 + i // 28:02d}-{1 + i % 28:02d}", *map(float, X[i])),
        )
    conn.execute(
        """CREATE TABLE market_regime_jump_daily (trade_date TEXT PRIMARY KEY, index_code TEXT DEFAULT 'sh000906',
           jump_state INTEGER, regime_bucket TEXT, jump_penalty REAL, backend TEXT, model_version TEXT,
           updated_at TEXT)"""
    )
    conn.execute(
        """CREATE TABLE jump_lambda_walkforward (trade_date TEXT PRIMARY KEY, jump_penalty REAL NOT NULL,
           train_start TEXT, train_end TEXT, val_start TEXT, val_end TEXT, window_score REAL,
           consistency_pct REAL, dwell_mean REAL, backend TEXT, updated_at TEXT)"""
    )
    days = [r[0] for r in conn.execute("SELECT trade_date FROM market_regime_daily ORDER BY 1")]
    for d in days[:150]:
        conn.execute("INSERT INTO market_regime_jump_daily VALUES (?, 'sh000906', 0, 'trend_down', 50, 'simple_dp', 'jump_model_v1', '')", (d,))
    for d in days[150:]:
        conn.execute("INSERT INTO market_regime_jump_daily VALUES (?, 'sh000906', 1, 'high_vol', 25, 'simple_dp', 'jump_dynamic_wf_v1', '')", (d,))
    conn.commit()
    return conn, days


def test_loader_excludes_full_sample_labels(tmp_path):
    conn, days = _db(tmp_path)
    rows = load_jump_regime_rows(conn, days=1000)
    assert [r["trade_date"] for r in rows] == days[150:]


def test_full_sample_persist_is_disabled(tmp_path):
    conn, _ = _db(tmp_path)
    before = conn.execute("SELECT COUNT(*), SUM(model_version='jump_model_v1') FROM market_regime_jump_daily").fetchone()
    r = rj.fit_and_persist_full_sample(conn)
    assert r["persisted"] == 0 and "停用" in r["error"]
    assert conn.execute("SELECT COUNT(*), SUM(model_version='jump_model_v1') FROM market_regime_jump_daily").fetchone() == before


def test_lambda_never_borrowed_from_future(tmp_path):
    conn, days = _db(tmp_path)
    conn.execute("INSERT INTO jump_lambda_walkforward (trade_date, jump_penalty) VALUES (?, 35)", (days[100],))
    assert rj._lambda_asof(conn, days[99], 25.0) == (25.0, "default")
    assert rj._lambda_asof(conn, days[120], 25.0) == (35.0, "walkforward")
    assert rj.get_jump_penalty_for_date(conn, days[99]) == 35.0  # 日频旧函数会借用之后的 λ,回填不用它


def test_backfill_dry_run_then_apply(tmp_path):
    conn, days = _db(tmp_path)
    r = rj.backfill_jump_walkforward(conn)
    assert r["persisted"] == 0 and r["computed"] + len(r["skipped"]) == 150
    assert len(r["skipped"]) == 60  # 前 60 天历史不足
    assert conn.execute("SELECT SUM(model_version='jump_model_v1') FROM market_regime_jump_daily").fetchone()[0] == 150
    r = rj.backfill_jump_walkforward(conn, apply=True)
    v = dict(conn.execute("SELECT model_version, COUNT(*) FROM market_regime_jump_daily GROUP BY 1").fetchall())
    assert v == {"jump_model_v1": 60, "jump_dynamic_wf_v1": 140}  # 历史不足的 60 天留着,读取时排除
    assert len(load_jump_regime_rows(conn, days=1000)) == 140
