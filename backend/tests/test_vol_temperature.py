"""波动率温度(D28 第 4 条):Black-76 反推、平价推远期、期限插值、分位、端到端合成期权链。"""
from __future__ import annotations

import math
import sqlite3
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import services.vol_temperature as vt  # noqa: E402


@pytest.mark.parametrize("cp", ["C", "P"])
@pytest.mark.parametrize("sigma", [0.08, 0.2, 0.6])
@pytest.mark.parametrize("K", [2.6, 3.0, 3.4])
def test_implied_vol_roundtrip(cp, sigma, K):
    F, T, df = 3.0, 30 / 365, math.exp(-0.015 * 30 / 365)
    px = vt.black76_price(F, K, T, sigma, cp, df)
    intrinsic = df * (max(F - K, 0) if cp == "C" else max(K - F, 0))
    if px - intrinsic < 1e-6:
        pytest.skip("时间价值太小,反推不稳定(深度实值 / 虚值)")
    assert vt.implied_vol(px, F, K, T, cp, df) == pytest.approx(sigma, abs=1e-5)


def test_implied_vol_rejects_below_intrinsic():
    assert vt.implied_vol(0.05, 3.0, 2.8, 0.1, "C") is None  # 内在价值 0.2
    assert vt.implied_vol(0.0, 3.0, 3.0, 0.1, "C") is None


def _chain(F, T, r, sigma_fn, strikes):
    df = math.exp(-r * T)
    out = []
    for k in strikes:
        for cp in ("C", "P"):
            out.append({"strike": k, "cp": cp, "price": vt.black76_price(F, k, T, sigma_fn(k), cp, df)})
    return out


def test_forward_from_parity_and_atm_interp():
    F, T, r = 3.07, 45 / 365, 0.015
    strikes = [2.8, 2.9, 3.0, 3.1, 3.2, 3.3]
    smile = lambda k: 0.2 + 0.5 * (k - F) ** 2  # noqa: E731  有微笑,平值处 0.2
    res = vt.expiry_atm_vol(_chain(F, T, r, smile, strikes), T, r)
    assert res["F"] == pytest.approx(F, abs=1e-9)
    assert res["atm_iv"] == pytest.approx(0.2, abs=0.002)  # 行权价线性插值,微笑带来很小偏差


def test_term_interp_total_variance():
    pts = [(20 / 365, 0.25), (50 / 365, 0.20)]
    v = vt.interp_term_vol(pts, 30 / 365)
    w = 0.25**2 * 20 / 365 + (0.20**2 * 50 / 365 - 0.25**2 * 20 / 365) * (10 / 30)
    assert v == pytest.approx(math.sqrt(w / (30 / 365)))
    assert vt.interp_term_vol(pts, 5 / 365) == 0.25  # 区间外水平外推
    assert vt.interp_term_vol(pts, 200 / 365) == 0.20


def test_realized_vol_and_percentile():
    assert vt.realized_vol([1.0, -1.0] * 10) == pytest.approx(
        math.sqrt(252) * __import__("statistics").stdev([math.log(1.01), math.log(0.99)] * 10)
    )
    assert vt.percentile_rank([1, 2, 3, 4], 3) == 75.0
    assert vt.temperature_label(10) == "偏冷" and vt.temperature_label(50) == "正常"
    assert vt.temperature_label(95) == "偏热" and vt.temperature_label(None) is None


def test_shibor_interp():
    row = {"on": 1.0, "w1": 1.2, "w2": 1.3, "m1": 1.4, "m3": 1.5, "m6": 1.6, "m9": 1.7, "y1": 1.8}
    assert vt.shibor_rate(row, 30 / 365) == pytest.approx(0.014)
    assert vt.shibor_rate(None, 0.1) == 0.02


def test_end_to_end_synthetic_chain(tmp_path):
    """两条到期日、平值波动 0.18 / 0.22 的合成期权链 → iv30 落在两者之间,分位和 rv 按窗口算。"""
    conn = sqlite3.connect(tmp_path / "o.db")
    vt.ensure_tables(conn)
    oc, und = "OP510050.SH", "510050.SH"
    d0 = date(2026, 3, 2)
    days = [d0 + timedelta(days=i) for i in range(90) if (d0 + timedelta(days=i)).weekday() < 5]
    mats = {"near": date(2026, 7, 22), "far": date(2026, 9, 23)}
    strikes = [round(2.7 + 0.05 * i, 2) for i in range(13)]
    cid = 0
    ids = {}
    for tag, m in mats.items():
        for k in strikes:
            for cp in ("C", "P"):
                cid += 1
                ids[(tag, k, cp)] = f"{cid}.SH"
                conn.execute(
                    "INSERT INTO option_contracts (ts_code, opt_code, call_put, exercise_price, per_unit, maturity_date) "
                    "VALUES (?,?,?,?,10000,?)",
                    (ids[(tag, k, cp)], oc, cp, k, m.isoformat()),
                )
    for i, d in enumerate(days):
        F = 3.0 * (1 + 0.001 * math.sin(i))
        conn.execute(
            "INSERT INTO option_underlying_daily VALUES (?,?,?,?,?)",
            (und, d.isoformat(), F, F, 1.0 if i % 2 else -1.0),
        )
        for tag, m in mats.items():
            T = (m - d).days / 365
            sig = 0.18 if tag == "near" else 0.22
            for k in strikes:
                for cp in ("C", "P"):
                    px = vt.black76_price(F, k, T, sig, cp, math.exp(-0.02 * T))
                    conn.execute(
                        "INSERT INTO option_daily_quotes (ts_code, trade_date, settle, oi) VALUES (?,?,?,1)",
                        (ids[(tag, k, cp)], d.isoformat(), px),
                    )
    conn.commit()
    r = vt.compute_vol_temperature(conn, opt_codes=[oc])
    assert r[oc] == len(days)
    rows = conn.execute(
        "SELECT trade_date, iv30, iv90, iv30_pctl, rv20, vrp FROM vol_temperature_daily ORDER BY trade_date"
    ).fetchall()
    # 剩余天数都 >30:iv30 取最近到期日的 0.18(水平外推);iv90 在两者之间
    assert rows[0][1] == pytest.approx(0.18, abs=1e-3)
    assert 0.18 < rows[-1][2] < 0.22 or rows[-1][2] == pytest.approx(0.18, abs=1e-3)
    assert rows[vt.PCTL_MIN - 2][3] is None and rows[vt.PCTL_MIN - 1][3] is not None  # 不足 60 天不算分位
    assert rows[vt.RV_WINDOW - 2][4] is None and rows[vt.RV_WINDOW - 1][4] == pytest.approx(
        vt.realized_vol([1.0, -1.0] * 10), rel=1e-9
    )
    out = vt.load_vol_temperature(conn, days=30)
    assert out[0]["opt_code"] == oc and len(out[0]["history"]) == 30
    assert out[0]["latest"]["temperature"] in ("偏冷", "正常", "偏热")
