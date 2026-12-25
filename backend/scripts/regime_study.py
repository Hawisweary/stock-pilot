#!/usr/bin/env python3
"""D25 市场状态判断有没有用:规则、HMM、跳跃模型、聚类,只用当时能知道的数据逐日判断,拿来调仓位 / 换策略能不能多赚?(只读,不写库)

    python scripts/regime_study.py --staging DIR --cache DIR [--out x.json]

--staging 下要有 index_daily/(stage3_download.py --sets index_daily)。规则在看结果之前登记(SPEC)。只读到 2025-06-30,最终检验段(2025-07 起)不碰。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

os.environ.setdefault("OMP_NUM_THREADS", "1")
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from services import market_regime as mr  # noqa: E402
from services.d2_eval import nw_t  # noqa: E402
from services.regime_hmm import _state_feature_stats, map_states_to_buckets  # noqa: E402

SPEC = {
    "name": "regime", "version": 1,
    "question": "规则、HMM、跳跃模型、聚类四种市场状态判断,按状态调指数仓位能不能比'仓位不变'多赚?按状态换策略能不能比'不换'多赚?",
    "universe": {"index": "000906.SH", "also": ["000300.SH", "000905.SH", "000852.SH", "399006.SZ"]},
    "periods": {"train": ["2007-07-02", "2023-06-30"], "valid": ["2023-07-01", "2025-06-30"], "final": ["2025-07-01", None]},
    "horizon": 1, "primary_metric": "timing_t",
    "execution": "收盘后定状态,次日开盘调仓,收益按开盘到开盘算;每变动 100% 仓位扣 0.1%;空出来的钱不计利息",
    "position": {"trend_up": 0.9, "oscillation": 0.7, "trend_down": 0.5, "high_vol": 0.4},
    "models": {"features": "近 20 日涨跌、20 日波动、ADX、20 日均线斜率、距 60 日均线(和线上一样)", "states": 4, "min_days": 500, "refit": 20,
               "规则": "线上的阈值规则,只用指数行情(历史上没有广度数据);状态要连续几天才确认,从确认那天起算,不倒填",
               "跳跃": "线上口径:最近 560 天,每天用当天之前的数据拟合,λ = 25", "HMM": "对角高斯,最近 1250 天,每 20 天重估,只用过滤概率", "聚类": "同 HMM 的窗口,KMeans"},
    "rule": {"alpha": 0.10, "t_valid": 1.645,
             "timing": "每天 (当天仓位 − 这一段的平均仓位) × 指数收益 − 换仓成本,Newey-West t(滞后 20)。9 个信号双侧 p 做 Holm 校正,训练段 < 0.10 而且多赚,验证段也多赚且 t > 1.645 = 收下;训练段过了、验证段同方向但不显著 = 有苗头;其余 = 没用",
             "switch": "每 20 天换成'过去 500 天里,和今天同一状态的日子平均赚得最多'的策略(至少 40 天样本,不够就不换),换一次扣 0.3%。和 7 个策略平均买比,4 个状态模型 + '不看状态只挑过去最好的'共 5 个做 Holm,门槛同上;还要两段都强过'不看状态'"},
    "seed": 7,
    "variants": {"规则": {"kind": "state"}, "跳跃": {"kind": "state"}, "HMM": {"kind": "state"}, "聚类": {"kind": "state"},
                 "20日动量": {"kind": "control"}, "200日均线": {"kind": "control"}, "波动定仓": {"kind": "control"}, "逻辑回归": {"kind": "control"}, "LightGBM": {"kind": "control"}},
    "switch_variants": ["规则", "跳跃", "HMM", "聚类", "不看状态"],
    "controls": {"20日动量": "近 20 日涨 = 满仓,否则空仓", "200日均线": "在均线上方满仓,否则空仓", "波动定仓": "仓位 = 15% ÷ 近 20 日年化波动,最多满仓",
                 "逻辑回归": "9 个行情特征预测之后 20 天涨不涨,概率高于训练样本的上涨比例 = 满仓,否则空仓;每 20 天重训", "LightGBM": "同上"},
    "diagnostics": ["不参与判定:另外 4 个指数", "不参与判定:每种状态之后 20 天的平均涨跌和波动", "不参与判定:线上'倒填'口径的规则多出多少虚假收益", "不参与判定:HMM 用全部历史拟合再回看"],
    "limits": ["规则的阈值是 2026-08 用近两三年数据调的,验证段对它不算样本外", "价格指数不含分红", "换策略的比较只有 2018 年以后", "没测神经网络(环境里没有 torch)"],
}
IDX, STATES = SPEC["universe"]["index"], ("规则", "跳跃", "HMM", "聚类")
FEATS = ["return_20d", "volatility_20", "adx", "ma20_slope", "price_vs_ma60"]
MORE = FEATS + ["return_60d", "volatility_60", "price_vs_ma20", "rsi_14"]


# ── 特征和状态 ──────────────────────────────────────────────


def load_index(staging: Path, code: str, end: str) -> pd.DataFrame:
    d = pd.read_parquet(staging / "index_daily" / f"{code}.parquet").dropna(subset=["open", "high", "low", "close"])
    d.index = pd.to_datetime(d["trade_date"].astype(str)).dt.strftime("%Y-%m-%d")
    return d.sort_index().loc[:end, ["open", "high", "low", "close"]].astype(float)


def features(px: pd.DataFrame) -> pd.DataFrame:
    """逐日用线上的函数算特征和原始状态,只给它截至当天的行情。"""
    k = [{"date": i, **r} for i, r in zip(px.index, px.to_dict("records"))]
    rows = {k[i]["date"]: mr.classify_regime(k[max(0, i - 69):i + 1]) for i in range(mr.REGIME_MIN_BARS - 1, len(k))}
    return pd.DataFrame.from_dict(rows, orient="index")[["regime", *MORE]]


def confirm(raw: list[str]) -> list[str]:
    """连续几天才确认,从确认那天起生效。"""
    return mr.apply_regime_persistence(raw, min_days_for=mr.persistence_min_days_for_regime)


def backfilled(raw: list[str], default: str = "oscillation") -> list[str]:
    """线上 2026-12-26 前的写法:够天数的整段都算新状态(倒填),只用来量它虚高多少。"""
    out: list[str] = []
    i = 0
    while i < len(raw):
        j = i
        while j < len(raw) and raw[j] == raw[i]:
            j += 1
        out += [raw[i] if j - i >= mr.persistence_min_days_for_regime(raw[i]) else out[-1] if out else default] * (j - i)
        i = j
    return out


def buckets_of(X: np.ndarray, labels: np.ndarray) -> dict[int, str]:
    return map_states_to_buckets(_state_feature_stats(X, labels))


def _scale(X: np.ndarray):
    sd = X.std(axis=0)
    return X.mean(axis=0), np.where(sd < 1e-9, 1.0, sd)


def jump_states(X: np.ndarray, start: int, every: int = 1) -> list:
    from services.regime_jump import LIVE_WINDOW_DAYS, fit_jump, predict_jump_buckets

    out, fit = [None] * len(X), None
    for t in range(start, len(X)):
        if fit is None or (t - start) % every == 0:
            fit = fit_jump(X[max(0, t - LIVE_WINDOW_DAYS + 1):t], jump_penalty=25.0, backend="simple")
        out[t] = predict_jump_buckets(fit, [""], X[t:t + 1])[0]["regime_bucket"]
    return out


def cluster_states(X: np.ndarray, start: int, window: int = 1250) -> list:
    from sklearn.cluster import KMeans

    out = [None] * len(X)
    for t in range(start, len(X), SPEC["models"]["refit"]):
        W = X[max(0, t - window):t]
        mu, sd = _scale(W)
        km = KMeans(4, n_init=10, random_state=SPEC["seed"]).fit((W - mu) / sd)
        name = buckets_of(W, km.labels_)
        for i, s in enumerate(km.predict((X[t:t + SPEC["models"]["refit"]] - mu) / sd)):
            out[t + i] = name[int(s)]
    return out


class HMM:
    """对角高斯 HMM,EM 估计;对外只给过滤概率(只看当天及以前)。"""

    def __init__(self, k: int = 4, seed: int = 7):
        self.k, self.seed, self.mu = k, seed, None

    def _b(self, X):
        z = ((X[:, None] - self.mu) ** 2 / self.var + np.log(2 * np.pi * self.var)).sum(axis=2) * -0.5
        top = z.max(axis=1, keepdims=True)
        return np.exp(z - top), top[:, 0]

    def _forward(self, b):
        a, c, p = np.empty_like(b), np.empty(len(b)), self.pi
        for t in range(len(b)):
            p = (p if t == 0 else p @ self.A) * b[t]
            c[t] = p.sum() + 1e-300
            p = a[t] = p / c[t]
        return a, c

    def fit(self, X, iters: int = 60, tol: float = 1e-4):
        from sklearn.cluster import KMeans

        if self.mu is None:
            lab = KMeans(self.k, n_init=10, random_state=self.seed).fit_predict(X)
            self.mu = np.array([X[lab == j].mean(axis=0) for j in range(self.k)])
            self.var = np.array([X[lab == j].var(axis=0) + 0.05 for j in range(self.k)])
            self.A, self.pi = np.full((self.k, self.k), 0.05 / (self.k - 1)), np.full(self.k, 1 / self.k)
            np.fill_diagonal(self.A, 0.95)
        old, self.ll = -np.inf, []
        for _ in range(iters):
            b, top = self._b(X)
            a, c = self._forward(b)
            g = np.empty_like(a)
            beta, xi = np.ones(self.k), np.zeros((self.k, self.k))
            g[-1] = a[-1]
            for t in range(len(X) - 2, -1, -1):
                w = b[t + 1] * beta / c[t + 1]
                xi += a[t][:, None] * w
                beta = self.A @ w
                g[t] = a[t] * beta
            self.A = self.A * xi + 1e-6
            self.A /= self.A.sum(axis=1, keepdims=True)
            self.pi, n = g[0] / g[0].sum(), g.sum(axis=0)[:, None] + 1e-9
            self.mu = g.T @ X / n
            self.var = np.maximum(g.T @ X ** 2 / n - self.mu ** 2, 0) + 0.02
            ll = float(np.log(c).sum() + top.sum())
            self.ll.append(ll)
            if ll - old < tol * len(X) and np.isfinite(old):
                break
            old = ll
        return self

    def filtered(self, X):
        return self._forward(self._b(X)[0])[0].argmax(axis=1)


def hmm_states(X: np.ndarray, start: int, window: int = 1250) -> list:
    out, step = [None] * len(X), SPEC["models"]["refit"]
    prev = None
    for t in range(start, len(X), step):
        w0 = max(0, t - window)
        W = X[w0:t]
        mu, sd = _scale(W)
        h = HMM(seed=SPEC["seed"])
        if prev is not None:                                       # 从上次的参数接着估(换算到新的标准化)
            m0, s0, p = prev
            h.mu, h.var, h.A, h.pi = (p.mu * s0 + m0 - mu) / sd, p.var * (s0 / sd) ** 2, p.A.copy(), p.pi.copy()
        h.fit((W - mu) / sd, 60 if prev is None else 10)
        prev = (mu, sd, h)
        st = h.filtered((X[w0:t + step] - mu) / sd)
        name = buckets_of(W, st[:t - w0])
        for i, s in enumerate(st[t - w0:]):
            out[t + i] = name[int(s)]
    return out


def hindsight_hmm(X: np.ndarray) -> list:
    mu, sd = _scale(X)
    st = HMM(seed=SPEC["seed"]).fit((X - mu) / sd).filtered((X - mu) / sd)
    name = buckets_of(X, st)
    return [name[int(s)] for s in st]


# ── 对照:监督学习 ──────────────────────────────────────────


def supervised(F: np.ndarray, up: np.ndarray, start: int, kind: str) -> np.ndarray:
    """up[t] = 次日开盘起 20 天涨不涨,第 t + 21 天开盘才知道 → 第 s 天收盘只能用 t ≤ s − 21 的。"""
    import lightgbm as lgb
    from sklearn.linear_model import LogisticRegression

    out, step = np.full(len(F), np.nan), SPEC["models"]["refit"]
    for t in range(start, len(F), step):
        A, y = F[:t - 20], up[:t - 20]
        mu, sd = _scale(A)
        if kind == "LightGBM":
            p = lgb.train({"objective": "binary", "num_leaves": 7, "learning_rate": 0.05, "min_data_in_leaf": 100, "seed": SPEC["seed"], "num_threads": 1, "verbose": -1}, lgb.Dataset(A, y), 100).predict(F[t:t + step])
        else:
            p = LogisticRegression(C=0.1, max_iter=500).fit((A - mu) / sd, y).predict_proba((F[t:t + step] - mu) / sd)[:, 1]
        out[t:t + step] = p > y.mean()
    return out


# ── 评价 ───────────────────────────────────────────────────


def signals(px: pd.DataFrame, every: int) -> tuple[pd.DataFrame, pd.DataFrame]:
    """→ (每天的状态, 每天收盘定的仓位)。"""
    f = features(px)
    X, start = f[FEATS].to_numpy(float), SPEC["models"]["min_days"] + 21
    raw = f["regime"].tolist()
    st = pd.DataFrame({"规则": [mr.regime_bucket(s) for s in confirm(raw)], "跳跃": jump_states(X, start, every), "HMM": hmm_states(X, start), "聚类": cluster_states(X, start)}, index=f.index)
    st["规则(倒填)"] = [mr.regime_bucket(s) for s in backfilled(raw)]
    st["HMM(回看)"] = hindsight_hmm(X)
    st.iloc[:start] = None
    pos = st.apply(lambda c: c.map(SPEC["position"])).astype(float)
    o = px["open"].reindex(f.index)
    up = (o.shift(-21) / o.shift(-1) > 1).to_numpy(float)
    pos["20日动量"] = (f["return_20d"] > 0).astype(float)
    pos["200日均线"] = (px["close"] > px["close"].rolling(200).mean()).astype(float).reindex(f.index)
    pos["波动定仓"] = (0.15 / f["volatility_20"].clip(lower=0.01)).clip(upper=1)
    for k in ("逻辑回归", "LightGBM"):
        pos[k] = supervised(f[MORE].to_numpy(float), up, start, k)
    pos.iloc[:start] = np.nan
    return st, pos


def timing(pos: np.ndarray, ret: np.ndarray, cost: float = 0.001) -> dict:
    """pos[t] 收盘定、次日开盘成交;ret[t] = 次日开盘到后天开盘。"""
    ok = np.isfinite(pos) & np.isfinite(ret)
    p, r = pos[ok], ret[ok]
    net = p * r - cost * np.abs(np.diff(p, prepend=p[0]))
    d = net - p.mean() * r
    nav = np.cumprod(1 + net)
    full = np.cumprod(1 + r)
    return {"gain_ann_pct": round(float(d.mean() * 24400), 2), "t": round(nw_t(d, 20), 2), "avg_pos": round(float(p.mean()), 2),
            "sharpe": round(float(net.mean() / net.std() * 244 ** 0.5), 2), "hold_sharpe": round(float(r.mean() / r.std() * 244 ** 0.5), 2),
            "mdd_pct": round(float((nav / np.maximum.accumulate(nav) - 1).min() * 100), 1), "hold_mdd_pct": round(float((full / np.maximum.accumulate(full) - 1).min() * 100), 1),
            "changes_per_year": round(float((np.abs(np.diff(p)) > 0.05).mean() * 244), 1), "days": int(ok.sum())}


def holm(p: dict) -> dict:
    run, out = 0.0, {}
    for i, k in enumerate(sorted(p, key=p.get)):
        run = max(run, min(1.0, p[k] * (len(p) - i)))
        out[k] = run
    return out


def decide(res: dict, key: str = "gain_ann_pct", beat: str | None = None) -> None:
    """就地加 p_holm、verdict。beat:还要两段都强过的那个对照。"""
    from scipy.stats import norm

    R = SPEC["rule"]
    p = holm({k: float(2 * norm.sf(abs(r["train"]["t"]))) if r["train"]["t"] == r["train"]["t"] else 1.0 for k, r in res.items()})
    for k, r in res.items():
        a, b = r["train"], r["valid"]
        r["p_holm"] = round(p[k], 4)
        good = p[k] < R["alpha"] and a[key] > 0 and b[key] > 0
        if beat and k != beat:
            good = good and all(r[g][key] > res[beat][g][key] for g in ("train", "valid"))
        r["verdict"] = "没用" if not good else "收下" if b["t"] > R["t_valid"] else "有苗头"


def after(st: pd.Series, o: pd.Series, q: np.ndarray) -> dict:
    """每种状态之后 20 天的平均涨跌、年化波动(%),和占比。"""
    r1 = o.shift(-2) / o.shift(-1) - 1
    f20 = (o.shift(-21) / o.shift(-1) - 1).to_numpy()
    v20 = (r1[::-1].rolling(20).std()[::-1] * 244 ** 0.5).to_numpy()
    out = {}
    for b in mr.REGIME_BUCKET_ORDER:
        w = q & (st == b).to_numpy() & np.isfinite(f20)
        out[b] = {"share_pct": round(100 * float(w.sum() / max(1, q.sum())), 1), "next20_pct": round(float(f20[w].mean() * 100), 2) if w.any() else None, "next20_vol_pct": round(float(v20[w].mean() * 100), 1) if w.any() else None}
    return out


# ── 按状态换策略 ───────────────────────────────────────────


def book_returns(staging: str, cache: Path) -> pd.DataFrame:
    """7 个只靠行情的策略每天的净收益(几个开始日平均)。"""
    f = cache / "book_returns_2025-06-30.parquet"
    if not f.exists():
        from scripts import strategy_checkup as ck
        from scripts.strategy_variants import POOL, Books

        m, sig, _, first, _ = ck.load_all(staging, cache)
        bk = Books(m, sig, first, SPEC["seed"])
        pd.DataFrame({k: bk.run(k)[0] for k in bk.plan if k != POOL}, index=list(m.days)).to_parquet(f)
    return pd.read_parquet(f).dropna()


def switch(R: np.ndarray, state: np.ndarray | None, lookback: int = 500, step: int = 20, need: int = 40, cost: float = 0.003) -> tuple[np.ndarray, list]:
    """第 t 天收盘后决定,第 t + 1 天换,从第 t + 2 天的收益算起。state[t] 和 R[:t+1] 都是当时已知的。没到 lookback 天之前为空。"""
    T, out, cur, log = len(R), np.full(len(R), np.nan), None, []
    for t in range(lookback - 1, T - 2, step):
        w = R[t - lookback + 1:t + 1]
        if state is not None:                                      # 第 s 天的收益归给 s − 1 天收盘时的状态
            same = np.array([s == state[t] for s in state[t - lookback:t]]) if t >= lookback else np.array([False] + [s == state[t] for s in state[:t]])
            w = w[same]
        best = int(w.mean(axis=0).argmax()) if len(w) >= need else cur
        end = min(T, t + 2 + step)
        if best is None:
            continue
        out[t + 2:end] = R[t + 2:end, best]
        if cur is not None and best != cur:
            out[t + 2] -= cost
        log.append(best)
        cur = best
    return out, log


def one_index(job: tuple) -> tuple:
    staging, code, every = job
    px = load_index(Path(staging), code, SPEC["periods"]["valid"][1])
    st, pos = signals(px, every)
    return code, px, st, pos


def segments(days: pd.Index) -> dict:
    P = SPEC["periods"]
    return {g: np.asarray((days >= P[g][0]) & (days <= P[g][1])) for g in ("train", "valid")}


def main(argv=None) -> int:
    from concurrent.futures import ProcessPoolExecutor

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--staging", required=True)
    ap.add_argument("--cache", type=Path, required=True)
    ap.add_argument("--out", type=Path)
    a = ap.parse_args(argv)
    t0 = time.time()
    with ProcessPoolExecutor(4) as ex:
        got = {c: x for c, *x in ex.map(one_index, [(a.staging, IDX, 1)] + [(a.staging, c, 5) for c in SPEC["universe"]["also"]])}
    print(f"状态算完 {time.time() - t0:.0f} 秒", flush=True)
    res, also, extra = {}, {}, {}
    for code, (px, st, pos) in got.items():
        o = px["open"].reindex(pos.index)
        ret, seg = (o.shift(-2) / o.shift(-1) - 1).to_numpy(), segments(pos.index)
        r = {k: {g: timing(np.where(q, pos[k], np.nan), ret) for g, q in seg.items()} for k in pos}
        if code == IDX:
            res = {k: r[k] for k in SPEC["variants"]}
            extra["虚假收益"] = {k: r[k] for k in ("规则(倒填)", "HMM(回看)")}
            extra["之后20天"] = {k: {g: after(st[k], o, q) for g, q in seg.items()} for k in STATES}
            both = st["规则"].notna().to_numpy()
            extra["规则倒填改了几天_pct"] = round(100 * float((st["规则"] != st["规则(倒填)"])[both].mean()), 1)
            extra["两两一致_pct"] = {f"{x}|{y}": round(100 * float((st[x] == st[y])[both].mean()), 1) for i, x in enumerate(STATES) for y in STATES[i + 1:]}
            main_state = st
        else:
            also[code] = {k: {g: [r[k][g]["gain_ann_pct"], r[k][g]["t"]] for g in seg} for k in SPEC["variants"]}
    decide(res)
    R = book_returns(a.staging, a.cache)
    S, seg = main_state.reindex(R.index), segments(R.index)
    ew, sw = R.mean(axis=1).to_numpy(), {}
    for k in SPEC["switch_variants"]:
        x, log = switch(R.to_numpy(), None if k == "不看状态" else S[k].tolist())
        sw[k] = {"switches": int(sum(p != q for p, q in zip(log, log[1:]))), "decisions": len(log)}
        for g, q in seg.items():
            d = (x - ew)[q & np.isfinite(x)]
            sw[k][g] = {"diff_ann_pct": round(float(d.mean() * 24400), 2), "t": round(nw_t(d, 20), 2), "days": len(d)}
    decide(sw, "diff_ann_pct", "不看状态")
    for name, x in (("调仓位", res), ("换策略", sw), ("另外的指数", also), ("附带", extra)):
        print(f"== {name}")
        for k, r in x.items():
            print(k, json.dumps(r, ensure_ascii=False))
    if a.out:
        a.out.write_text(json.dumps({"spec": SPEC, "results": res, "switch": sw, "also": also, "extra": extra}, ensure_ascii=False, indent=1, default=float) + "\n", encoding="utf-8")
    print(f"{time.time() - t0:.0f} 秒")
    return 0


if __name__ == "__main__":
    sys.exit(main())
