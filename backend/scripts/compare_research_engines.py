"""只读对比:研究层日线取 SQLite 和取 ArcticDB(AFR_RESEARCH_ENGINE=arctic)的结果差多少(D7 读取方迁移第 1 批)。

    python scripts/compare_research_engines.py              # 前瞻收益 + 价格回测 + 向量化动量回测
    python scripts/compare_research_engines.py --report x.json

不写任何库:前瞻收益只读;价格回测(price_backtest)和向量化回测(backtest_vector)本身不落库。
主回测 run_backtest 会写 backtest_runs,这里不跑。切不切换由人看完结果再定。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))


def _with(engine: str, fn):
    old = os.environ.get("AFR_RESEARCH_ENGINE")
    os.environ["AFR_RESEARCH_ENGINE"] = engine
    try:
        t = time.time()
        return fn(), round(time.time() - t, 1)
    finally:
        if old is None:
            os.environ.pop("AFR_RESEARCH_ENGINE", None)
        else:
            os.environ["AFR_RESEARCH_ENGINE"] = old


def compare_forward(days: int = 20) -> dict:
    from services import ic_engine as ie

    a, ta = _with("sqlite", lambda: ie._load_price_forward_returns_uncached(days))
    b, tb = _with("arctic", lambda: ie._load_price_forward_returns_uncached(days))
    both = [(c, d, a[c][d], b[c][d]) for c in a if c in b for d in a[c] if d in b[c]]
    if not both:
        return {"both": 0}
    x = np.array([r[2] for r in both])
    y = np.array([r[3] for r in both])
    diff = np.abs(x - y)
    worst = sorted(both, key=lambda r: -abs(r[2] - r[3]))[:5]
    return {
        "forward_days": days, "secs": {"sqlite": ta, "arctic": tb},
        "sqlite_points": sum(map(len, a.values())), "arctic_points": sum(map(len, b.values())), "both": len(both),
        "within_0.05pp": round(float(np.mean(diff <= 0.05)), 4), "over_1pp": round(float(np.mean(diff > 1)), 4),
        "over_10pp": round(float(np.mean(diff > 10)), 5), "corr": round(float(np.corrcoef(x, y)[0, 1]), 4),
        "worst": [[c, d, round(p, 2), round(q, 2)] for c, d, p, q in worst],
    }


def _metrics(r: dict) -> dict:
    if not isinstance(r, dict):
        return {"result": str(r)[:80]}
    if r.get("error"):
        return {"error": r["error"]}
    keys = ("total_return_pct", "annualized_return_pct", "max_drawdown_pct", "sharpe", "win_rate_pct", "trade_count")
    m = r.get("metrics") if isinstance(r.get("metrics"), dict) else r
    return {k: m.get(k) for k in keys if k in m}


def compare_backtests() -> dict:
    from services.backtest_vector import run_momentum_backtest_polars
    from services.price_backtest import run_price_backtest

    out = {}
    for name, fn in (("price_backtest", lambda: run_price_backtest(days=120, top_n=5, lookback=20)),
                     ("polars_momentum", lambda: run_momentum_backtest_polars(days=120, top_n=5, lookback=20))):
        row = {}
        for eng in ("sqlite", "arctic"):
            try:
                r, t = _with(eng, fn)
                row[eng] = {**_metrics(r), "secs": t}
            except Exception as e:  # 单个回测出错不影响其余对比
                row[eng] = {"exception": f"{type(e).__name__}: {e}"[:160]}
        out[name] = row
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--report", default=None)
    args = ap.parse_args(argv)
    res = {"forward_returns": compare_forward(20), "backtests": compare_backtests()}
    print("[对比] 前瞻收益:", json.dumps(res["forward_returns"], ensure_ascii=False))
    for k, v in res["backtests"].items():
        print(f"[对比] {k}:", json.dumps(v, ensure_ascii=False, default=str))
    if args.report:
        with open(args.report, "w", encoding="utf-8") as f:
            json.dump(res, f, ensure_ascii=False, indent=2, default=str)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
