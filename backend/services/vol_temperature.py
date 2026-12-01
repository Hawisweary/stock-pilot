"""波动率温度(D28 第 4 条):ETF 期权 30 天平值隐含波动率、一年分位、已实现波动、VRP、期限斜率。

定位:风险状态和仓位的输入,不做涨跌信号(隐含波动率分位预测未来波动强,预测方向弱)。

口径(method v1):
- 价格用交易所结算价 settle(收盘价在冷门合约上可能很旧);上交所 ETF 期权是欧式
- 每个到期日:找认购、认沽结算价差最小的行权价,用平价公式推远期 F = K + e^{rT}(C − P)
  (不需要现货和分红假设);r 取 Shibor 按期限线性插值
- 每个行权价的隐含波动率 = 认购、认沽两边 Black-76 反推后取平均;在 F 两侧最近的两个行权价之间
  按行权价线性插值得到该到期日的平值波动率
- 30 / 90 天:按总方差 σ²T 在相邻到期日之间线性插值;剩余不足 7 天的到期日不用;
  目标期限落在可用到期日之外时取最近到期日的波动率(水平外推)
- 一年分位:当天 iv30 在最近 252 个交易日(含当天)里的百分位,不足 60 天不算
- 已实现波动 rv20:标的 ETF 近 20 日对数收益(用 pct_chg,含分红除权调整)年化标准差
- VRP = iv30 − rv20;期限斜率 = iv30 − iv90(正 = 近月更贵,通常有事件或避险需求)
"""
from __future__ import annotations

import math
import sqlite3
from bisect import bisect_left
from datetime import date
from typing import Any, Iterable

METHOD_VERSION = "atm_b76_v1"
UNDERLYINGS = {  # 期权标的代码 → (标的 ETF ts_code, 显示名)
    "OP510050.SH": ("510050.SH", "上证50ETF"),
    "OP510300.SH": ("510300.SH", "沪深300ETF(沪)"),
}
MIN_DAYS_TO_EXPIRY = 7
PCTL_WINDOW = 252
PCTL_MIN = 60
RV_WINDOW = 20
TEMP_BANDS = ((20.0, "偏冷"), (80.0, "正常"), (101.0, "偏热"))


# ── 定价与反推 ──────────────────────────────────────────────────────────────


def _ncdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def black76_price(F: float, K: float, T: float, sigma: float, cp: str, df: float = 1.0) -> float:
    if T <= 0 or sigma <= 0:
        intrinsic = max(F - K, 0.0) if cp == "C" else max(K - F, 0.0)
        return df * intrinsic
    sd = sigma * math.sqrt(T)
    d1 = (math.log(F / K) + 0.5 * sd * sd) / sd
    d2 = d1 - sd
    if cp == "C":
        return df * (F * _ncdf(d1) - K * _ncdf(d2))
    return df * (K * _ncdf(-d2) - F * _ncdf(-d1))


def implied_vol(price: float, F: float, K: float, T: float, cp: str, df: float = 1.0) -> float | None:
    """二分法反推;价格不高于折现内在价值或高于上限时返回 None。"""
    if price is None or price <= 0 or T <= 0 or F <= 0 or K <= 0:
        return None
    intrinsic = df * (max(F - K, 0.0) if cp == "C" else max(K - F, 0.0))
    upper = df * (F if cp == "C" else K)
    if price <= intrinsic + 1e-10 or price >= upper:
        return None
    lo, hi = 1e-4, 5.0
    for _ in range(100):
        mid = 0.5 * (lo + hi)
        if black76_price(F, K, T, mid, cp, df) > price:
            hi = mid
        else:
            lo = mid
        if hi - lo < 1e-7:
            break
    return 0.5 * (lo + hi)


# ── 单个到期日的平值波动率 ──────────────────────────────────────────────────


def expiry_atm_vol(chain: list[dict[str, Any]], T: float, r: float) -> dict[str, Any] | None:
    """chain: [{strike, cp('C'/'P'), price}] 同一到期日。返回 {F, atm_iv, n}。"""
    by_k: dict[float, dict[str, float]] = {}
    for c in chain:
        p = c.get("price")
        if p is None or p <= 0:
            continue
        slot = by_k.setdefault(round(float(c["strike"]), 4), {})
        # 同一行权价同方向多份(调整合约)时取价格较高的那份不合适,取先到的即可;调用方已按持仓排序
        slot.setdefault(c["cp"], float(p))
    pairs = sorted((k, v["C"], v["P"]) for k, v in by_k.items() if "C" in v and "P" in v)
    if len(pairs) < 2:
        return None
    k0, c0, p0 = min(pairs, key=lambda x: abs(x[1] - x[2]))
    disc = math.exp(-r * T)
    F = k0 + (c0 - p0) / disc
    if F <= 0:
        return None
    ivs: list[tuple[float, float]] = []
    for k, c, p in pairs:
        a = implied_vol(c, F, k, T, "C", disc)
        b = implied_vol(p, F, k, T, "P", disc)
        vals = [v for v in (a, b) if v is not None]
        if vals:
            ivs.append((k, sum(vals) / len(vals)))
    if not ivs:
        return None
    ks = [k for k, _ in ivs]
    i = bisect_left(ks, F)
    if i == 0:
        atm = ivs[0][1]
    elif i >= len(ivs):
        atm = ivs[-1][1]
    else:
        (k1, v1), (k2, v2) = ivs[i - 1], ivs[i]
        w = (F - k1) / (k2 - k1) if k2 > k1 else 0.0
        atm = v1 + w * (v2 - v1)
    return {"F": F, "atm_iv": atm, "n": len(ivs)}


def interp_term_vol(points: list[tuple[float, float]], T_target: float) -> float | None:
    """points: [(T, σ)] 按 T 升序;总方差线性插值,区间外水平外推。"""
    pts = sorted(points)
    if not pts:
        return None
    if T_target <= pts[0][0]:
        return pts[0][1]
    if T_target >= pts[-1][0]:
        return pts[-1][1]
    for (t1, s1), (t2, s2) in zip(pts, pts[1:]):
        if t1 <= T_target <= t2:
            w1, w2 = s1 * s1 * t1, s2 * s2 * t2
            w = w1 + (w2 - w1) * (T_target - t1) / (t2 - t1)
            return math.sqrt(max(w, 0.0) / T_target)
    return None


def shibor_rate(row: dict[str, float] | None, T: float) -> float:
    """Shibor(%)按期限线性插值成连续复利近似的小数利率;缺失时 2%。"""
    if not row:
        return 0.02
    tenors = [(1 / 365, "on"), (7 / 365, "w1"), (14 / 365, "w2"), (30 / 365, "m1"), (91 / 365, "m3"),
              (182 / 365, "m6"), (273 / 365, "m9"), (1.0, "y1")]
    pts = [(t, row[k]) for t, k in tenors if row.get(k) is not None]
    if not pts:
        return 0.02
    if T <= pts[0][0]:
        return pts[0][1] / 100
    if T >= pts[-1][0]:
        return pts[-1][1] / 100
    for (t1, r1), (t2, r2) in zip(pts, pts[1:]):
        if t1 <= T <= t2:
            return (r1 + (r2 - r1) * (T - t1) / (t2 - t1)) / 100
    return 0.02


def realized_vol(pct_chgs: list[float]) -> float | None:
    """pct_chg(%)序列 → 年化对数收益标准差(样本标准差)。"""
    rets = [math.log(1 + p / 100) for p in pct_chgs if p is not None and p > -100]
    if len(rets) < 2:
        return None
    m = sum(rets) / len(rets)
    var = sum((x - m) ** 2 for x in rets) / (len(rets) - 1)
    return math.sqrt(var * 252)


def percentile_rank(history: list[float], value: float) -> float:
    return 100.0 * sum(1 for h in history if h <= value) / len(history)


def temperature_label(pctl: float | None) -> str | None:
    if pctl is None:
        return None
    for bound, label in TEMP_BANDS:
        if pctl < bound:
            return label
    return TEMP_BANDS[-1][1]


# ── 库表 ────────────────────────────────────────────────────────────────────


def ensure_tables(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS option_contracts (
            ts_code TEXT PRIMARY KEY, opt_code TEXT, name TEXT, call_put TEXT,
            exercise_price REAL, per_unit REAL, exercise_type TEXT,
            list_date TEXT, maturity_date TEXT, delist_date TEXT,
            updated_at TEXT DEFAULT (datetime('now')));
        CREATE INDEX IF NOT EXISTS idx_optc_code ON option_contracts(opt_code, maturity_date);
        CREATE TABLE IF NOT EXISTS option_daily_quotes (
            ts_code TEXT, trade_date TEXT, close REAL, settle REAL, pre_settle REAL,
            vol REAL, amount REAL, oi REAL, PRIMARY KEY (ts_code, trade_date));
        CREATE INDEX IF NOT EXISTS idx_optq_date ON option_daily_quotes(trade_date);
        CREATE TABLE IF NOT EXISTS option_underlying_daily (
            ts_code TEXT, trade_date TEXT, close REAL, pre_close REAL, pct_chg REAL,
            PRIMARY KEY (ts_code, trade_date));
        CREATE TABLE IF NOT EXISTS shibor_daily (
            trade_date TEXT PRIMARY KEY, "on" REAL, w1 REAL, w2 REAL, m1 REAL, m3 REAL,
            m6 REAL, m9 REAL, y1 REAL);
        CREATE TABLE IF NOT EXISTS vol_temperature_daily (
            opt_code TEXT, trade_date TEXT, underlying TEXT, spot REAL, forward REAL,
            iv30 REAL, iv90 REAL, iv30_pctl REAL, rv20 REAL, vrp REAL, term_slope REAL,
            n_expiries INTEGER, n_strikes INTEGER, method_version TEXT,
            updated_at TEXT DEFAULT (datetime('now')),
            PRIMARY KEY (opt_code, trade_date));
        """
    )
    conn.commit()


def _shibor_asof(conn: sqlite3.Connection, d: str) -> dict[str, float] | None:
    row = conn.execute(
        'SELECT "on", w1, w2, m1, m3, m6, m9, y1 FROM shibor_daily WHERE trade_date<=? '
        "ORDER BY trade_date DESC LIMIT 1",
        (d,),
    ).fetchone()
    if not row:
        return None
    return dict(zip(("on", "w1", "w2", "m1", "m3", "m6", "m9", "y1"), row))


def compute_day(conn: sqlite3.Connection, opt_code: str, d: str) -> dict[str, Any] | None:
    """某标的某交易日的 iv30 / iv90(分位、rv、vrp 另算)。"""
    rows = conn.execute(
        """SELECT c.maturity_date, c.exercise_price, c.call_put, q.settle, q.close, q.oi
           FROM option_daily_quotes q JOIN option_contracts c ON c.ts_code = q.ts_code
           WHERE c.opt_code=? AND q.trade_date=? AND c.maturity_date > ?
           ORDER BY q.oi DESC""",
        (opt_code, d, d),
    ).fetchall()
    if not rows:
        return None
    d0 = date.fromisoformat(d)
    shibor = _shibor_asof(conn, d)
    chains: dict[str, list[dict[str, Any]]] = {}
    for mat, k, cp, settle, close, _oi in rows:
        price = settle if settle and settle > 0 else close
        chains.setdefault(mat, []).append({"strike": k, "cp": cp, "price": price})
    points: list[tuple[float, float]] = []
    fwd_near = None
    n_strikes = 0
    for mat in sorted(chains):
        days = (date.fromisoformat(mat) - d0).days
        if days < MIN_DAYS_TO_EXPIRY:
            continue
        T = days / 365.0
        res = expiry_atm_vol(chains[mat], T, shibor_rate(shibor, T))
        if res is None:
            continue
        points.append((T, res["atm_iv"]))
        n_strikes += res["n"]
        if fwd_near is None:
            fwd_near = res["F"]
    if not points:
        return None
    return {
        "iv30": interp_term_vol(points, 30 / 365),
        "iv90": interp_term_vol(points, 90 / 365),
        "forward": fwd_near,
        "n_expiries": len(points),
        "n_strikes": n_strikes,
    }


def compute_vol_temperature(
    conn: sqlite3.Connection,
    dates: Iterable[str] | None = None,
    opt_codes: Iterable[str] = tuple(UNDERLYINGS),
) -> dict[str, int]:
    """逐标的逐日计算并写入 vol_temperature_daily。dates 缺省 = 有期权行情但还没算过的日子。

    分位和 rv 依赖之前的 iv30 / 标的行情,所以按日期升序算。
    """
    ensure_tables(conn)
    out: dict[str, int] = {}
    for oc in opt_codes:
        und = UNDERLYINGS[oc][0]
        if dates is None:
            todo = [
                r[0] for r in conn.execute(
                    """SELECT DISTINCT q.trade_date FROM option_daily_quotes q
                       JOIN option_contracts c ON c.ts_code=q.ts_code
                       WHERE c.opt_code=? AND q.trade_date NOT IN
                         (SELECT trade_date FROM vol_temperature_daily WHERE opt_code=?)
                       ORDER BY 1""",
                    (oc, oc),
                )
            ]
        else:
            todo = sorted(set(dates))
        n = 0
        for d in todo:
            res = compute_day(conn, oc, d)
            if res is None or res["iv30"] is None:
                continue
            hist = [
                r[0] for r in conn.execute(
                    """SELECT iv30 FROM vol_temperature_daily WHERE opt_code=? AND trade_date<? AND iv30 IS NOT NULL
                       ORDER BY trade_date DESC LIMIT ?""",
                    (oc, d, PCTL_WINDOW - 1),
                )
            ]
            window = hist + [res["iv30"]]
            pctl = percentile_rank(window, res["iv30"]) if len(window) >= PCTL_MIN else None
            pcts = [
                r[0] for r in conn.execute(
                    """SELECT pct_chg FROM option_underlying_daily WHERE ts_code=? AND trade_date<=?
                       ORDER BY trade_date DESC LIMIT ?""",
                    (und, d, RV_WINDOW),
                )
            ]
            rv = realized_vol(pcts) if len(pcts) == RV_WINDOW else None
            spot = conn.execute(
                "SELECT close FROM option_underlying_daily WHERE ts_code=? AND trade_date=?", (und, d)
            ).fetchone()
            conn.execute(
                """INSERT OR REPLACE INTO vol_temperature_daily
                   (opt_code, trade_date, underlying, spot, forward, iv30, iv90, iv30_pctl, rv20, vrp,
                    term_slope, n_expiries, n_strikes, method_version, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,datetime('now'))""",
                (
                    oc, d, und, spot[0] if spot else None, res["forward"], res["iv30"], res["iv90"], pctl, rv,
                    (res["iv30"] - rv) if rv is not None else None,
                    (res["iv30"] - res["iv90"]) if res["iv90"] is not None else None,
                    res["n_expiries"], res["n_strikes"], METHOD_VERSION,
                ),
            )
            n += 1
            if n % 200 == 0:
                conn.commit()
        conn.commit()
        out[oc] = n
    return out


def load_vol_temperature(conn: sqlite3.Connection, days: int = 260) -> list[dict[str, Any]]:
    """接口用:每个标的最新值 + 近 days 个交易日序列。"""
    if not conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='vol_temperature_daily'"
    ).fetchone():
        return []
    out = []
    for oc, (und, name) in UNDERLYINGS.items():
        rows = conn.execute(
            """SELECT trade_date, spot, iv30, iv90, iv30_pctl, rv20, vrp, term_slope
               FROM vol_temperature_daily WHERE opt_code=? ORDER BY trade_date DESC LIMIT ?""",
            (oc, days),
        ).fetchall()
        if not rows:
            continue
        keys = ("trade_date", "spot", "iv30", "iv90", "iv30_pctl", "rv20", "vrp", "term_slope")
        hist = [dict(zip(keys, r)) for r in reversed(rows)]
        latest = dict(hist[-1])
        latest["temperature"] = temperature_label(latest.get("iv30_pctl"))
        out.append({"opt_code": oc, "underlying": und, "name": name, "latest": latest, "history": hist})
    return out
