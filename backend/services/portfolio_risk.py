"""D29.5 组合事前风险(只读,按需计算,不写库)。

当前持仓 × 过去 250 个交易日的前复权日收益(ArcticDB),现金按 0 收益计入权重。
  - VaR / ES:1 日和 10 日,95% / 99%;五种算法并列(历史、正态、t、Cornish-Fisher、蒙特卡洛块自助)。
  - 成分 VaR(欧拉分解,正态口径):每只持仓的风险贡献,加总等于组合正态 VaR;按行业汇总。
  - 压力测试:把当前持仓放回 A 股历史情景;情景期没有行情的股票用同行业等权代替并标注。
  - 主动风险:相对组合基准(按策略风格,含分红)的跟踪误差、信息比率、超额 NW t。
  - VaR 回验:模拟盘每日快照的日收益 vs 滚动 120 日历史 VaR(95%),Kupiec 检验。

所有数字是历史统计,不是预测。不依赖因子风险模型(D14 是之后的第二步)。
"""
from __future__ import annotations

import math
from typing import Optional

import numpy as np
import pandas as pd

LOOKBACK = 250
CONFS = (0.95, 0.99)
HORIZONS = (1, 10)
MC_PATHS = 5000
SCENARIOS = [  # (名称, 起, 止) —— 起止都含;起点前一交易日收盘到止点收盘
    ("2015-06 股灾", "2015-06-15", "2015-07-08"),
    ("2015-08 二次下跌", "2015-08-18", "2015-08-26"),
    ("2016-01 熔断", "2016-01-04", "2016-01-28"),
    ("2018 全年", "2018-01-29", "2018-12-28"),
    ("2018-10", "2018-10-08", "2018-10-18"),
    ("2020-02-03 疫情后开盘", "2020-02-03", "2020-02-03"),
    ("2024-01 小盘踩踏", "2024-01-22", "2024-02-05"),
]


# ---------------------------------------------------------------- 纯函数(可单测)

def _z(c: float) -> float:
    from scipy.stats import norm
    return float(norm.ppf(c))


def var_es(r: np.ndarray, conf: float, horizon: int = 1, rng: Optional[np.random.Generator] = None) -> dict:
    """日收益序列 r → 各算法的 VaR / ES(正数 = 亏损比例)。10 日:参数法按 √h 缩放,历史法用重叠 h 日累计,
    蒙特卡洛用平稳块自助法拼 h 日路径。"""
    from scipy.stats import norm, t as tdist

    r = np.asarray(r, float)
    r = r[np.isfinite(r)]
    out: dict = {}
    if len(r) < 60:
        return {"error": "日收益不足 60 天"}
    mu, sd = r.mean(), r.std(ddof=1)
    a = 1 - conf
    # 历史法
    hr = r if horizon == 1 else pd.Series(r).rolling(horizon).sum().dropna().values
    q = np.quantile(hr, a)
    out["historical"] = {"var": -q, "es": -hr[hr <= q].mean()}
    # 正态
    z = norm.ppf(a)
    m_h, s_h = mu * horizon, sd * math.sqrt(horizon)
    out["normal"] = {"var": -(m_h + z * s_h), "es": -(m_h - s_h * norm.pdf(z) / a)}
    # t 分布:用超额峰度定自由度(ν = 6/κ + 4),再把方差对齐到样本方差
    k = float(pd.Series(r).kurt())
    nu = float(np.clip(6 / k + 4, 2.5, 30)) if k > 0 else 30.0
    scale = s_h * math.sqrt((nu - 2) / nu)
    tq = tdist.ppf(a, nu)
    es_t = (tdist.pdf(tq, nu) / a) * (nu + tq ** 2) / (nu - 1)
    out["student_t"] = {"var": -(m_h + tq * scale), "es": -(m_h - scale * es_t), "nu": round(nu, 1)}
    # Cornish-Fisher(偏度 + 峰度修正分位;ES 用修正分位以下的正态近似不可靠,这里按历史法比例缩放)
    sk = float(pd.Series(r).skew())
    zc = z + (z ** 2 - 1) * sk / 6 + (z ** 3 - 3 * z) * k / 24 - (2 * z ** 3 - 5 * z) * sk ** 2 / 36
    v_cf = -(m_h + zc * s_h)
    hv = out["historical"]
    out["cornish_fisher"] = {"var": v_cf, "es": v_cf * (hv["es"] / hv["var"]) if hv["var"] > 0 else None}
    # 蒙特卡洛:平稳块自助法(平均块长 10),保留波动聚集
    from services.mc_bootstrap import stationary_bootstrap_idx

    rng = rng or np.random.default_rng(7)
    idx = stationary_bootstrap_idx(len(r), MC_PATHS, 10, rng)[:, :horizon] if horizon <= len(r) else None
    sims = r[idx].sum(axis=1)
    qm = np.quantile(sims, a)
    out["monte_carlo"] = {"var": -qm, "es": -sims[sims <= qm].mean()}
    for m in out.values():
        for kk in ("var", "es"):
            if m.get(kk) is not None:
                m[kk] = round(float(m[kk]) * 100, 2)
    return out


def component_var(R: np.ndarray, w: np.ndarray, conf: float = 0.95) -> tuple[float, np.ndarray]:
    """正态口径的欧拉分解:VaR_p = z σ_p,成分 i = w_i (Σw)_i / σ_p · z,加总等于 VaR_p(不含均值项)。"""
    cov = np.cov(R, rowvar=False, ddof=1)
    cov = np.atleast_2d(cov)
    sw = cov @ w
    sp = math.sqrt(max(float(w @ sw), 0.0))
    z = _z(conf)
    if sp == 0:
        return 0.0, np.zeros_like(w)
    comp = w * sw / sp * z
    return z * sp, comp


def kupiec(n: int, x: int, conf: float) -> dict:
    """Kupiec 超限次数检验(LR_pof ~ χ²(1))。n 天里超限 x 次,期望 (1-conf)·n。"""
    from scipy.stats import chi2

    p = 1 - conf
    if n == 0:
        return {"n": 0}
    ph = x / n
    def ll(q):  # noqa: E306
        return (n - x) * math.log(1 - q) + (x * math.log(q) if x else 0.0) if 0 < q < 1 else 0.0
    lr = -2 * (ll(p) - (ll(ph) if 0 < ph < 1 else 0.0))
    return {"n": n, "exceed": x, "expected": round(p * n, 1), "lr": round(lr, 2),
            "p_value": round(float(1 - chi2.cdf(lr, 1)), 3), "ok": bool(1 - chi2.cdf(lr, 1) > 0.05)}


def nw_t(x: np.ndarray, lag: int = 5) -> Optional[float]:
    x = np.asarray(x, float)
    x = x[np.isfinite(x)]
    n = len(x)
    if n < 30:
        return None
    u = x - x.mean()
    s = u @ u / n
    for k in range(1, lag + 1):
        s += 2 * (1 - k / (lag + 1)) * (u[k:] @ u[:-k]) / n
    return round(float(x.mean() / math.sqrt(s / n)), 2) if s > 0 else None


# ---------------------------------------------------------------- 数据

def _holdings(conn, portfolio_id: int) -> tuple[Optional[dict], list[dict]]:
    p = conn.execute("SELECT id, name, cash FROM portfolios WHERE id=?", (portfolio_id,)).fetchone()
    if not p:
        return None, []
    rows = conn.execute(
        """SELECT s.code, s.name, COALESCE(s.industry_sw, '其他'), pp.shares, pp.avg_cost
           FROM portfolio_positions pp JOIN stocks s ON s.id = pp.stock_id
           WHERE pp.portfolio_id=? AND pp.shares > 0""", (portfolio_id,)).fetchall()
    return {"id": p[0], "name": p[1], "cash": float(p[2] or 0)}, [
        {"code": r[0], "name": r[1], "industry": r[2] or "其他", "shares": int(r[3]), "avg_cost": r[4]} for r in rows]


def _closes(codes: list[str], start, end=None) -> pd.DataFrame:
    from services import arctic_store as st

    lib = st.get_library(st.LIB_CN, create=False)
    df = st.read_daily(pd.Timestamp(start), pd.Timestamp(end) if end else None, codes=st.to_ts_codes(codes),
                       columns=["close"], adjust="qfq", lib=lib)
    if df.empty:
        return pd.DataFrame()
    w = df["close"].unstack("ts_code")
    w.columns = [c.split(".")[0] for c in w.columns]
    w.index = pd.to_datetime(w.index)
    return w.loc[:, ~w.columns.duplicated()]


def _raw_last_close(codes: list[str]) -> pd.Series:
    """估值用原始价(不复权)最近收盘。"""
    from services import arctic_store as st

    lib = st.get_library(st.LIB_CN, create=False)
    last = st.last_date(st.DAILY, lib)
    df = st.read_daily(last - pd.Timedelta(days=20), None, codes=st.to_ts_codes(codes), columns=["close"], lib=lib)
    s = df["close"].groupby(level="ts_code").last()
    s.index = [c.split(".")[0] for c in s.index]
    return s[~s.index.duplicated()]


def _industry_proxy(industry: str, start: str, end: str, conn) -> Optional[float]:
    codes = [r[0] for r in conn.execute("SELECT code FROM stocks WHERE industry_sw=? AND code IS NOT NULL", (industry,))]
    if not codes:
        return None
    c = _closes(codes, pd.Timestamp(start) - pd.Timedelta(days=15), end)
    return _window_return(c, start, end).mean() if not c.empty else None


def _window_return(c: pd.DataFrame, start: str, end: str) -> pd.Series:
    """起点前一交易日收盘 → 止点收盘的累计收益;窗口里没有行情的为 NaN。"""
    before = c.loc[: pd.Timestamp(start) - pd.Timedelta(days=1)]
    inside = c.loc[pd.Timestamp(start): pd.Timestamp(end)]
    if before.empty or inside.empty:
        return pd.Series(np.nan, index=c.columns)
    p0 = before.iloc[-1]
    p1 = inside.ffill().iloc[-1]
    return (p1 / p0 - 1).where(before.iloc[-1].notna() & inside.notna().any())


# ---------------------------------------------------------------- 主入口

def compute_portfolio_risk(portfolio_id: int, lookback: int = LOOKBACK, with_stress: bool = True) -> dict:
    from db_util import connect_db

    conn = connect_db(ro=True)
    try:
        p, hold = _holdings(conn, portfolio_id)
        if p is None:
            return {"error": f"组合 {portfolio_id} 不存在"}
        if not hold:
            return {"portfolio": p, "error": "没有持仓"}
        codes = [h["code"] for h in hold]
        px = _raw_last_close(codes)
        for h in hold:
            h["value"] = float(px.get(h["code"], np.nan) * h["shares"]) if h["code"] in px.index else None
        hold = [h for h in hold if h["value"]]
        equity = sum(h["value"] for h in hold) + p["cash"]
        for h in hold:
            h["weight"] = h["value"] / equity
        codes = [h["code"] for h in hold]
        c = _closes(codes, pd.Timestamp.today() - pd.Timedelta(days=int(lookback * 1.6) + 30))
        R = c.pct_change(fill_method=None).iloc[1:].tail(lookback)
        w = np.array([h["weight"] for h in hold])
        Rm = R.reindex(columns=codes)
        notes = []
        thin = [cd for cd in codes if Rm[cd].notna().sum() < lookback * 0.6]
        if thin:
            notes.append(f"{len(thin)} 只历史不足 {int(lookback * 0.6)} 天(新股或长期停牌),缺的日子按 0 收益算:{', '.join(thin[:5])}")
        Rf = Rm.fillna(0.0).values
        rp = Rf @ w
        out: dict = {
            "portfolio": {**p, "equity": round(equity, 2), "stock_weight_pct": round(float(w.sum()) * 100, 1),
                          "positions": len(hold)},
            "window": {"start": str(R.index[0].date()), "end": str(R.index[-1].date()), "days": len(R)},
            "vol_ann_pct": round(float(rp.std(ddof=1) * math.sqrt(244) * 100), 2),
            "var_es": {f"{h}d_{int(cf * 100)}": var_es(rp, cf, h) for h in HORIZONS for cf in CONFS},
        }
        # 成分 VaR
        vp, comp = component_var(Rf, w, 0.95)
        rows = []
        for h, ci in zip(hold, comp):
            rows.append({"code": h["code"], "name": h["name"], "industry": h["industry"],
                         "weight_pct": round(h["weight"] * 100, 2),
                         "risk_pct": round(float(ci / vp * 100), 2) if vp else None,
                         "cvar_pct": round(float(ci * 100), 3)})
        rows.sort(key=lambda x: -(x["risk_pct"] or 0))
        ind: dict = {}
        for r in rows:
            g = ind.setdefault(r["industry"], {"industry": r["industry"], "weight_pct": 0.0, "risk_pct": 0.0, "n": 0})
            g["weight_pct"] += r["weight_pct"]
            g["risk_pct"] += r["risk_pct"] or 0
            g["n"] += 1
        out["component_var"] = {"method": "正态口径欧拉分解,1 日 95%;各项加总 = 组合 VaR", "var_pct": round(vp * 100, 3),
                                "positions": rows,
                                "industries": sorted(({**g, "weight_pct": round(g["weight_pct"], 2),
                                                       "risk_pct": round(g["risk_pct"], 2)} for g in ind.values()),
                                                     key=lambda x: -x["risk_pct"])}
        # 主动风险(基准按组合的策略定)
        from services.benchmarks import for_strategy

        st = conn.execute("SELECT default_strategy FROM portfolios WHERE id=?", (portfolio_id,)).fetchone()
        out["active"] = _active_risk(pd.Series(rp, index=R.index), for_strategy(st[0] if st else None))
        from services.factor_crowding import for_strategy as crowding_of

        out["crowding"] = crowding_of(st[0] if st else None)
        # 压力测试
        if with_stress:
            out["stress"] = _stress(hold, conn)
        # VaR 回验(模拟盘快照)
        out["var_backtest"] = _var_backtest(conn, portfolio_id)
        out["notes"] = notes + ["只用历史数据,不是预测;现金按 0 收益计入", "VaR / ES 为正数表示亏损占当前总资产的百分比"]
        return out
    finally:
        conn.close()


def _active_risk(rp: pd.Series, key: str) -> dict:
    from services.benchmarks import BENCHMARKS, series

    name, s = BENCHMARKS[key]["name"], series(key)
    if s is None:
        return {"error": f"{name}行情取不到"}
    b = s.set_axis(pd.to_datetime(s.index)).pct_change()
    d = pd.concat([rp, b], axis=1, keys=["p", "b"]).dropna()
    if len(d) < 60:
        return {"error": f"和{name}对齐后不足 60 天"}
    ex = d["p"] - d["b"]
    te = ex.std(ddof=1) * math.sqrt(244)
    beta = float(np.cov(d["p"], d["b"])[0, 1] / d["b"].var(ddof=1))
    return {"benchmark": name, "days": len(d), "tracking_error_pct": round(float(te * 100), 2),
            "excess_ann_pct": round(float(ex.mean() * 244 * 100), 2),
            "information_ratio": round(float(ex.mean() * 244 / te), 2) if te > 0 else None,
            "excess_nw_t": nw_t(ex.values), "beta": round(beta, 2),
            "note": "按当前持仓权重回看,不是组合真实历史"}


def _stress(hold: list[dict], conn) -> list[dict]:
    codes = [h["code"] for h in hold]
    c = _closes(codes, "2015-05-15", "2024-02-29")
    out = []
    proxy_cache: dict = {}
    for name, a, b in SCENARIOS:
        r = _window_return(c, a, b) if not c.empty else pd.Series(dtype=float)
        loss, proxied, missing = 0.0, [], []
        for h in hold:
            x = r.get(h["code"], np.nan)
            if not np.isfinite(x):
                key = (h["industry"], a, b)
                if key not in proxy_cache:
                    proxy_cache[key] = _industry_proxy(h["industry"], a, b, conn)
                x = proxy_cache[key]
                if x is None or not np.isfinite(x):
                    missing.append(h["code"])
                    continue
                proxied.append(h["code"])
            loss += h["weight"] * x
        out.append({"scenario": name, "start": a, "end": b, "portfolio_return_pct": round(float(loss) * 100, 2),
                    "proxied": proxied, "missing": missing})
    return out


def _var_backtest(conn, portfolio_id: int, window: int = 120, conf: float = 0.95) -> dict:
    rows = conn.execute("SELECT snapshot_date, total_value FROM portfolio_snapshots WHERE portfolio_id=? "
                        "ORDER BY snapshot_date", (portfolio_id,)).fetchall()
    s = pd.Series({r[0]: r[1] for r in rows if r[1]}, dtype=float)
    r = s.pct_change().dropna()
    if len(r) < window + 20:
        return {"error": f"模拟盘快照只有 {len(r)} 个日收益,不足 {window + 20} 天,先不回验"}
    q = r.rolling(window).quantile(1 - conf).shift(1)
    d = pd.concat([r, q], axis=1, keys=["r", "q"]).dropna()
    x = int((d["r"] < d["q"]).sum())
    return {"method": f"滚动 {window} 日历史 VaR({int(conf * 100)}%)vs 快照日收益", **kupiec(len(d), x, conf)}
