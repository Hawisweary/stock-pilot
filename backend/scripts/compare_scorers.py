"""只读对比:评分 / 指标用 SQLite 行情 vs ArcticDB 行情算,结果差多少(D7 读取方迁移第 3 批第 ② 组的准备)。

    python scripts/compare_scorers.py                         # 默认最新完整交易日
    python scripts/compare_scorers.py --date 2026-11-27 --report x.json

做法:在临时目录建两个"影子库",只放评分要读的表 —— `stocks`、空的 `comprehensive_scores` /
`volatility_forecast_daily`(从真实库抄表结构),以及 `stock_daily_quotes`:
- A 库:真实库里 [date − days, date] 的行情原样复制
- B 库:同一区间从 ArcticDB 生成 —— 前复权开高低收(以区间内最后一个复权因子为基准)、成交量按股、成交额按元、
  涨跌幅用 Tushare 的(已按除权调整)、换手率取 daily_basic;只要 `stocks` 表里有的股票
然后把各评分模块的 DB_PATH 指向影子库各跑一遍,评分代码一行不改。**真实库只读,结果只写进临时影子库。**

现在比的模块:风险分(risk_scorer)、情绪分(sentiment_scorer)、波动 / 流动性预测(volatility_forecast)、
市场特征(market_regime.compute_market_features)。其他第 ② 组模块按同样方式往 PROBES 里加。
"""
from __future__ import annotations

import argparse
import contextlib
import json
import math
import os
import sqlite3
import sys
import tempfile
import time
from datetime import date, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import config  # noqa: E402

QUOTE_COLS = ["stock_id", "trade_date", "open", "high", "low", "close", "volume", "amount", "change_pct",
              "turnover", "adj_close", "is_suspended"]


# ── 影子库 ─────────────────────────────────────────────────────────────


def _base(path: str, real: str) -> sqlite3.Connection:
    c = sqlite3.connect(path)
    src = sqlite3.connect(f"file:{real}?mode=ro", uri=True)
    try:
        for t in ("stocks", "comprehensive_scores", "volatility_forecast_daily"):
            row = src.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (t,)).fetchone()
            if row and row[0]:
                c.execute(row[0])
        cols = [r[1] for r in src.execute("PRAGMA table_info(stocks)")]
        rows = src.execute(f"SELECT {','.join(cols)} FROM stocks").fetchall()
        c.executemany(f"INSERT INTO stocks ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", rows)
    finally:
        src.close()
    c.execute("""CREATE TABLE stock_daily_quotes (id INTEGER PRIMARY KEY, stock_id INTEGER, trade_date TEXT,
                 open REAL, high REAL, low REAL, close REAL, volume REAL, amount REAL, change_pct REAL,
                 turnover REAL, adj_close REAL, is_suspended INTEGER DEFAULT 0)""")
    return c


def _index(c: sqlite3.Connection) -> None:
    c.execute("CREATE INDEX q_sd ON stock_daily_quotes(stock_id, trade_date)")
    c.execute("CREATE INDEX q_d ON stock_daily_quotes(trade_date)")
    c.commit()


def build_sqlite_shadow(path: str, real: str, start: str, end: str) -> int:
    c = _base(path, real)
    src = sqlite3.connect(f"file:{real}?mode=ro", uri=True)
    try:
        have = {r[1] for r in src.execute("PRAGMA table_info(stock_daily_quotes)")}
        cols = [x for x in QUOTE_COLS if x in have]
        rows = src.execute(f"SELECT {','.join(cols)} FROM stock_daily_quotes WHERE trade_date BETWEEN ? AND ?",
                           (start, end)).fetchall()
    finally:
        src.close()
    c.executemany(f"INSERT INTO stock_daily_quotes ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", rows)
    _index(c)
    c.close()
    return len(rows)


def build_arctic_shadow(path: str, real: str, start: str, end: str, lib=None) -> int:
    from services import arctic_store as st

    lib = lib or st.get_library(st.LIB_CN, create=False)
    c = _base(path, real)
    ids = {str(code): int(i) for i, code in c.execute("SELECT id, code FROM stocks").fetchall() if code}
    q = st.read_daily(start, end, columns=["open", "high", "low", "close", "volume", "amount", "change_pct"],
                      adjust="qfq", lib=lib)
    tr = st.read_panel(st.BASIC, start, end, columns=["turnover_rate"], lib=lib)
    df = q.join(tr, how="left").reset_index()
    df["stock_id"] = df["ts_code"].str[:6].map(ids)
    df = df[df["stock_id"].notna() & df["close"].notna()]
    df["trade_date"] = df["trade_date"].dt.strftime("%Y-%m-%d")
    df = df.rename(columns={"turnover_rate": "turnover"})
    df["adj_close"] = df["close"]
    df["is_suspended"] = 0
    df["stock_id"] = df["stock_id"].astype(int)
    rows = df[QUOTE_COLS].itertuples(index=False, name=None)
    c.executemany(f"INSERT INTO stock_daily_quotes ({','.join(QUOTE_COLS)}) VALUES ({','.join('?' * len(QUOTE_COLS))})",
                  [tuple(None if (isinstance(v, float) and math.isnan(v)) else v for v in r) for r in rows])
    _index(c)
    c.close()
    return len(df)


@contextlib.contextmanager
def _db(path: str, *modules):
    """把 config 和各模块里 import 进来的 DB_PATH 临时指向影子库。"""
    saved = [(config, config.DB_PATH)] + [(m, getattr(m, "DB_PATH", None)) for m in modules]
    try:
        config.DB_PATH = path
        for m in modules:
            if hasattr(m, "DB_PATH"):
                m.DB_PATH = path
        yield
    finally:
        for m, v in saved:
            if v is not None:
                m.DB_PATH = v


# ── 各模块 ─────────────────────────────────────────────────────────────


def probe_risk(path: str, d: str) -> dict:
    from services import risk_scorer as rs

    got: dict[int, float] = {}
    orig = rs.upsert_dimension_score
    rs.upsert_dimension_score = lambda sid, dim, v, calc_date=None: got.__setitem__(int(sid), float(v))
    try:
        with _db(path, rs):
            rs.compute_all_risk_scores(d)
    finally:
        rs.upsert_dimension_score = orig
    return got


def probe_sentiment(path: str, d: str) -> dict:
    from services import sentiment_scorer as ss

    with _db(path, ss):
        return {int(r["stock_id"]): float(r["score"]) for r in ss.compute_all_sentiment(d)}


def probe_vol_forecast(path: str, d: str) -> dict:
    from services import volatility_forecast as vf

    c = sqlite3.connect(path)
    try:
        vf.sync_forecast(c, trade_date=d)
        out = {}
        for sid, fv, lv, am in c.execute("""SELECT stock_id, forecast_vol_20, avg_turnover_20, amihud_illiq_20
                                             FROM volatility_forecast_daily WHERE trade_date=?""", (d,)):
            out[int(sid)] = fv
            out[f"turnover:{sid}"] = lv
            out[f"amihud:{sid}"] = am
        return out
    finally:
        c.close()


def probe_regime(path: str, d: str) -> dict:
    from services import market_regime as mr

    c = sqlite3.connect(path)
    try:
        with _db(path, mr):
            f = mr.compute_market_features(c, d)
        return {k: v for k, v in f.items() if isinstance(v, (int, float)) and not isinstance(v, bool)}
    finally:
        c.close()


PROBES = {"risk_score": probe_risk, "sentiment": probe_sentiment, "vol_forecast": probe_vol_forecast,
          "market_features": probe_regime}


# ── 比较 ─────────────────────────────────────────────────────────────


def _corr(x: list[float], y: list[float]) -> float | None:
    n = len(x)
    if n < 3:
        return None
    mx, my = sum(x) / n, sum(y) / n
    sx = math.sqrt(sum((a - mx) ** 2 for a in x))
    sy = math.sqrt(sum((b - my) ** 2 for b in y))
    return None if sx == 0 or sy == 0 else round(sum((a - mx) * (b - my) for a, b in zip(x, y)) / (sx * sy), 4)


def compare_series(a: dict, b: dict, codes: dict[int, str], top: int = 8) -> dict:
    groups: dict[str, list] = {}
    for k in set(a) & set(b):
        va, vb = a[k], b[k]
        if va is None or vb is None:
            continue
        g = k.split(":")[0] if isinstance(k, str) else "value"
        groups.setdefault(g, []).append((k, float(va), float(vb)))
    out = {"only_sqlite": len(set(a) - set(b)), "only_arctic": len(set(b) - set(a))}
    for g, xs in groups.items():
        diffs = sorted(xs, key=lambda t: -abs(t[2] - t[1]))
        same = sum(1 for _, x, y in xs if abs(x - y) <= 1e-6 * max(1.0, abs(x)))
        def name(k):
            sid = int(str(k).split(":")[-1])
            return codes.get(sid, str(sid))
        out[g] = {"both": len(xs), "same": round(same / len(xs), 4) if xs else None,
                  "corr": _corr([x for _, x, _ in xs], [y for _, _, y in xs]),
                  "worst": [(name(k), round(x, 4), round(y, 4)) for k, x, y in diffs[:top]]}
    return out


def compare_dict(a: dict, b: dict) -> dict:
    return {k: (a.get(k), b.get(k)) for k in sorted(set(a) | set(b))}


def run(d: str, days: int = 400, real: str | None = None, lib=None, probes=None) -> dict:
    real = real or config.DB_PATH
    start = (date.fromisoformat(d) - timedelta(days=days)).isoformat()
    t0 = time.time()
    with tempfile.TemporaryDirectory(prefix="cmp_scorers_") as tmp:
        pa, pb = os.path.join(tmp, "sqlite.db"), os.path.join(tmp, "arctic.db")
        na = build_sqlite_shadow(pa, real, start, d)
        nb = build_arctic_shadow(pb, real, start, d, lib=lib)
        codes = dict(sqlite3.connect(pa).execute("SELECT id, code FROM stocks").fetchall())
        res = {"date": d, "window": [start, d], "rows": {"sqlite": na, "arctic": nb}, "probes": {}}
        for name in (probes or PROBES):
            fn = PROBES[name]
            try:
                ta = time.time(); ra = fn(pa, d); ta = time.time() - ta
                tb = time.time(); rb = fn(pb, d); tb = time.time() - tb
                cmp = compare_dict(ra, rb) if name == "market_features" else compare_series(ra, rb, codes)
                res["probes"][name] = {"secs": [round(ta, 1), round(tb, 1)], **({"features": cmp} if name == "market_features" else cmp)}
            except Exception as e:  # noqa: BLE001  一个模块出错不影响其他
                res["probes"][name] = {"exception": f"{type(e).__name__}: {e}"[:200]}
    res["secs"] = round(time.time() - t0, 1)
    return res


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--date", default=None, help="默认最新完整交易日")
    ap.add_argument("--days", type=int, default=400)
    ap.add_argument("--report", default=None)
    a = ap.parse_args(argv)
    d = a.date or config.latest_trading_date()
    r = run(d, a.days)
    print(f"[对比] {d} 窗口 {r['window']} 行数 {r['rows']} 用时 {r['secs']}s")
    for name, v in r["probes"].items():
        if "exception" in v:
            print(f"[对比] {name} 报错 {v['exception']}")
        elif name == "market_features":
            print(f"[对比] {name} " + json.dumps(v["features"], ensure_ascii=False, default=str)[:900])
        else:
            for g, s in v.items():
                if isinstance(s, dict):
                    print(f"[对比] {name}.{g} 两边都有 {s['both']} · 完全相同 {s['same']} · 相关 {s['corr']} · 差最大 {s['worst'][:5]}")
            print(f"[对比] {name} 只 SQLite 有 {v['only_sqlite']} · 只 ArcticDB 有 {v['only_arctic']} · 用时 {v['secs']}")
    if a.report:
        with open(a.report, "w", encoding="utf-8") as fh:
            json.dump(r, fh, ensure_ascii=False, indent=2, default=str)
    return 0


if __name__ == "__main__":
    sys.exit(main())
