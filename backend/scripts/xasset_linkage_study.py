"""D30 跨资产联动研究(只读,不写库)。

外部序列(期货、航运、加密、地缘、美股)→ A 股 / 美股股票组,三种检验:
  同日相关       外部当日变化 vs 股票组当日收益(暴露,不能交易)
  次日开盘买     外部第 t 日变化 → 股票组 t+1 开盘到收盘的超额(外部 t 日数据在 A 股 / 美股 t+1 开盘前已知)
  20 日          外部过去 20 日变化 → 股票组未来 20 日(t+1..t+20)超额,重叠样本用 Newey-West t
超额 = 股票组 − 基准(A 股全 A 等权,含区间内退市股;美股 SPY);股票组就是基准时用原始收益。

样本切开:发现段(--split 之前,默认 2015-01-01..2021-12-31)、验证段(之后)。
多重检验:发现段的次日、20 日两种检验一起做 Benjamini–Hochberg;
通过 = 发现段 BH q < --q 且验证段同方向、单侧 p < 0.05(t > 1.645)。发现段不足 250 天的只报不评。

行业归属:ArcticDB 有 sw_member 时按每月第一个交易日的申万行业(SW2021)分组,否则退回 stocks 表当前分类并在报告里标明;
概念板块只有当前成分(有前视)。

用法:
  python scripts/xasset_linkage_study.py [--map xasset_map.yaml] [--gpr-file data_gpr_daily_recent.xls]
         [--start 2015-01-01] [--split 2021-12-31] [--q 0.10] [--only bdi,btc] [--report out.json] [--cache-dir DIR]
"""
from __future__ import annotations

import argparse
import io
import json
import math
import os
import pickle
import sys
import time
import warnings
from typing import Callable, Dict, Optional

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
warnings.filterwarnings("ignore")

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MIN_DISCOVERY_DAYS = 250


# ---------- 纯函数(有单测) ----------

def nw_t(x: np.ndarray, y: np.ndarray, lag: int) -> float:
    """标准化后 x·y 均值的 Newey-West t(Bartlett 核)。"""
    x = (x - x.mean()) / x.std()
    y = (y - y.mean()) / y.std()
    u = x * y
    n = len(u)
    b = u.mean()
    e = u - b
    v = (e @ e) / n
    for k in range(1, lag + 1):
        v += 2 * (1 - k / (lag + 1)) * (e[k:] @ e[:-k]) / n
    return float(b / math.sqrt(v / n)) if v > 0 else float("nan")


def p_two_sided(t: float) -> float:
    return float(math.erfc(abs(t) / math.sqrt(2))) if t == t else float("nan")


def bh_qvalues(p: list[float]) -> list[float]:
    """Benjamini–Hochberg q 值;NaN 原样返回。"""
    idx = [i for i, v in enumerate(p) if v == v]
    q = [float("nan")] * len(p)
    if not idx:
        return q
    ps = sorted(idx, key=lambda i: p[i])
    m = len(ps)
    prev = 1.0
    for rank in range(m, 0, -1):
        i = ps[rank - 1]
        prev = min(prev, p[i] * m / rank)
        q[i] = prev
    return q


def signals(x: pd.Series, kind: str) -> tuple[pd.Series, pd.Series]:
    """外部序列(已对齐到股票交易日)→(当日信号, 20 日信号)。"""
    if kind == "ret":
        lx = np.log(x.where(x > 0))
        return lx.diff(), lx.diff(20)
    if kind == "gpr":
        x = x.where(x > 0)                     # GPR 分项有 0 值,取对数前去掉
        ma = x.rolling(30, min_periods=20).mean()
        return np.log(x) - np.log(ma), np.log(ma).diff(20)
    return x.diff(), x.rank(pct=True)          # level


def align(s: pd.Series, days: pd.DatetimeIndex) -> pd.Series:
    """取当天及以前最新值(外部 t 日数据在股票 t+1 开盘前已知)。"""
    s = s.dropna()
    s = s[~s.index.duplicated(keep="last")].sort_index()
    return s.reindex(s.index.union(days)).ffill().reindex(days)


def pair_stats(x: pd.Series, kind: str, gr: pd.Series, goc: pd.Series, br: Optional[pd.Series], boc: Optional[pd.Series],
               lo: Optional[pd.Timestamp] = None, hi: Optional[pd.Timestamp] = None) -> dict:
    """一个外部序列 × 一个股票组在 [lo, hi] 里的三种检验。br / boc 为 None 时不减基准。
    外部序列没有更新的日子(节假日、周末对齐出来的重复值)不计入当日检验。"""
    days = gr.dropna().index
    xa = align(x, days)
    d1, s20 = signals(xa, kind)
    exc = gr - br if br is not None else gr
    eoc = goc - boc if boc is not None else goc
    fresh = xa.diff() != 0 if kind != "level" else pd.Series(True, index=days)
    sel = pd.Series(True, index=days)
    first_ok = x.dropna().index.min() + pd.Timedelta(days=45) if x.notna().any() else days.max()
    sel &= days >= first_ok
    if lo is not None:
        sel &= days >= lo
    if hi is not None:
        sel &= days <= hi
    out: dict = {"days": 0}
    d = pd.DataFrame({"x": d1, "g": gr, "e": eoc.shift(-1)})[sel & fresh].dropna()
    if len(d) < 60:
        return out
    out["start"] = str(d.index.min().date())
    out["days"] = int(len(d))
    out["same_day_corr"] = round(float(d["x"].corr(d["g"])), 4)
    c1 = float(d["x"].corr(d["e"]))
    out["next_open_corr"] = round(c1, 4)
    out["next_open_t"] = round(c1 * math.sqrt(len(d)), 2)
    f20 = exc[::-1].rolling(20).sum()[::-1].shift(-1)
    m = pd.DataFrame({"a": s20, "b": f20})[sel].dropna()
    if len(m) >= 60:
        out["d20_corr"] = round(float(m["a"].corr(m["b"])), 4)
        out["d20_nw_t"] = round(nw_t(m["a"].values, m["b"].values, 20), 2)
    return out


def verdict(rows: list[dict], q: float) -> None:
    """就地加 BH q 值和是否通过。"""
    tests = [("next_open", "next_open_t"), ("d20", "d20_nw_t")]
    ps, where = [], []
    for i, r in enumerate(rows):
        disc = r.get("discovery") or {}
        for name, tk in tests:
            t = disc.get(tk)
            ok = disc.get("days", 0) >= MIN_DISCOVERY_DAYS and t is not None
            ps.append(p_two_sided(t) if ok else float("nan"))
            where.append((i, name, tk))
    qs = bh_qvalues(ps)
    for (i, name, tk), p, qq in zip(where, ps, qs):
        r = rows[i]
        val = (r.get("validation") or {}).get(tk)
        dt = (r.get("discovery") or {}).get(tk)
        r[f"{name}_p"] = None if p != p else round(p, 4)
        r[f"{name}_q"] = None if qq != qq else round(qq, 4)
        same = dt is not None and val is not None and np.sign(val) == np.sign(dt)
        r[f"{name}_pass"] = bool(qq == qq and qq < q and same and abs(val) > 1.645)
    for r in rows:
        r["passes"] = [n for n, _ in tests if r.get(f"{n}_pass")]


# ---------- 数据(网络 / 库;不写库) ----------

def _cached(cache_dir: Optional[str], key: str, fn: Callable[[], pd.Series]) -> pd.Series:
    if not cache_dir:
        return fn()
    os.makedirs(cache_dir, exist_ok=True)
    p = os.path.join(cache_dir, key.replace(":", "_").replace("/", "_").replace("^", "") + ".pkl")
    if os.path.exists(p) and time.time() - os.path.getmtime(p) < 20 * 3600:
        return pickle.load(open(p, "rb"))
    s = fn()
    pickle.dump(s, open(p, "wb"))
    return s


def _ser(df: pd.DataFrame, dcol: str, vcol: str) -> pd.Series:
    s = pd.Series(pd.to_numeric(df[vcol], errors="coerce").values, index=pd.to_datetime(df[dcol], errors="coerce"))
    s = s[s.index.notna()].dropna()
    return s[~s.index.duplicated(keep="last")].sort_index()


def _yf_frame(ticker: str) -> pd.DataFrame:
    import yfinance as yf

    df = yf.download(ticker, start="2014-06-01", progress=False, auto_adjust=True)
    if hasattr(df.columns, "levels"):
        df.columns = df.columns.get_level_values(0)
    df.index = pd.to_datetime(df.index).tz_localize(None)
    return df[["Open", "Close"]].dropna()


def load_series(source: str, gpr_file: Optional[str], cache_dir: Optional[str]) -> Optional[pd.Series]:
    import requests

    typ, _, arg = source.partition(":")
    if typ == "gpr":
        if not gpr_file:
            return None
        g = pd.read_excel(gpr_file)
        return pd.Series(g[arg].astype(float).values, index=pd.to_datetime(g["date"]))

    def fetch():
        import akshare as ak

        if typ == "akshare_freight":
            return _ser(ak.macro_china_freight_index(), "截止日期", arg)
        if typ == "akshare_sina":
            df = ak.futures_main_sina(symbol=arg)
            dc = [c for c in df.columns if "日期" in c or "date" in c.lower()][0]
            vc = [c for c in df.columns if "收盘" in c or "close" in c.lower()][0]
            return _ser(df, dc, vc)
        if typ == "akshare_wci":
            return _ser(ak.drewry_wci_index(), "date", "wci")
        if typ == "yfinance":
            return _yf_frame(arg)["Close"]
        if typ == "defillama_stablecoins":
            j = requests.get("https://stablecoins.llama.fi/stablecoincharts/all", timeout=30).json()
            return pd.Series([float(x["totalCirculatingUSD"]["peggedUSD"]) for x in j],
                             index=pd.to_datetime([int(x["date"]) for x in j], unit="s"))
        if typ == "fng":
            j = requests.get("https://api.alternative.me/fng/", params={"limit": 0}, timeout=30).json()["data"]
            return pd.Series([float(x["value"]) for x in j], index=pd.to_datetime([int(x["timestamp"]) for x in j], unit="s")).sort_index()
        raise ValueError(f"未知来源 {source}")

    return _cached(cache_dir, source, fetch)


def load_a_panels(start: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    """A 股前复权日收益和开盘→收盘收益(列 = 6 位代码),含区间内退市股。"""
    from services.research_quotes import arctic_delisted_codes, arctic_quotes, stock_codes

    active = list(stock_codes(True))
    codes = active + arctic_delisted_codes(start, None, active)
    q = arctic_quotes(start=start, columns=("open", "close"), codes=codes).sort_values(["code", "trade_date"])
    q["r"] = q.groupby("code")["close"].pct_change().clip(-0.21, 0.21)
    q["oc"] = (q["close"] / q["open"] - 1).clip(-0.21, 0.21)
    q = q.dropna(subset=["r"])
    R = q.pivot(index="trade_date", columns="code", values="r")
    OC = q.pivot(index="trade_date", columns="code", values="oc")
    R.index = OC.index = pd.to_datetime(R.index)
    return R, OC


def a_membership(kind: str, name: str, days: pd.DatetimeIndex, codes: pd.Index) -> tuple[pd.DataFrame, str]:
    """股票组成员矩阵(日期 × 代码,bool)和口径说明。sw1 / sw2 有 sw_member 时按月取当时行业。"""
    from db_util import connect_db

    if kind in ("sw1", "sw2"):
        try:
            from services import arctic_store as st
            from services import cn_reference as ref

            lib = st.get_library(st.LIB_CN, create=False)
            has_pit = lib.has_symbol(ref.SW_MEMBER)
        except Exception:
            has_pit = False
        if has_pit:
            col = "l1_name" if kind == "sw1" else "l2_name"
            month_first = pd.Series(days, index=days).groupby(days.to_period("M")).first()
            M = pd.DataFrame(False, index=days, columns=codes)
            for i, d in enumerate(month_first.values):
                m = ref.sw_industry_on(pd.Timestamp(d), lib=lib)
                mem = {str(t)[:6] for t, n in m[col].items() if n == name}
                nxt = month_first.values[i + 1] if i + 1 < len(month_first) else None
                rows = (days >= d) & ((days < nxt) if nxt is not None else True)
                M.loc[rows, M.columns.isin(mem)] = True
            return M, "当月申万(sw_member)"
        c = connect_db(ro=True)
        col = "industry_sw" if kind == "sw1" else "industry_sw2"
        mem = {r[0] for r in c.execute(f"select code from stocks where {col}=?", (name,))}
        c.close()
        return pd.DataFrame(np.broadcast_to(codes.isin(mem), (len(days), len(codes))), index=days, columns=codes), "当前分类(有前视)"
    if kind == "concept":
        c = connect_db(ro=True)
        mem = {r[0] for r in c.execute("select s.code from stock_concept_boards b join stocks s on s.id=b.stock_id where b.name=?", (name,))}
        c.close()
        return pd.DataFrame(np.broadcast_to(codes.isin(mem), (len(days), len(codes))), index=days, columns=codes), "当前概念成分(有前视)"
    raise ValueError(kind)


def group_returns(R: pd.DataFrame, OC: pd.DataFrame, M: pd.DataFrame) -> tuple[pd.Series, pd.Series, float]:
    """成员等权日收益、开盘→收盘收益、平均成员数。"""
    Rm, Om = R.where(M), OC.where(M)
    return Rm.mean(axis=1), Om.mean(axis=1), float(Rm.notna().sum(axis=1).mean())


def main(argv=None) -> int:
    import yaml

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--map", default=os.path.join(BACKEND, "xasset_map.yaml"))
    ap.add_argument("--gpr-file", default=None)
    ap.add_argument("--start", default="2015-01-01")
    ap.add_argument("--split", default="2021-12-31", help="发现段最后一天")
    ap.add_argument("--q", type=float, default=0.10)
    ap.add_argument("--only", default=None, help="只跑这些外部序列(逗号分隔的 id)")
    ap.add_argument("--report", default=None)
    ap.add_argument("--cache-dir", default=None, help="外部序列缓存目录(20 小时内复用);不给就每次重新下载")
    args = ap.parse_args(argv)

    cfg = yaml.safe_load(open(args.map, encoding="utf-8"))
    pairs = cfg["pairs"]
    if args.only:
        keep = set(args.only.split(","))
        pairs = [p for p in pairs if p["x"] in keep]
    split = pd.Timestamp(args.split)
    t0 = time.time()

    need_a = any(not p["g"].startswith("us:") for p in pairs)
    R = OC = None
    if need_a:
        R, OC = load_a_panels((pd.Timestamp(args.start) - pd.Timedelta(days=40)).strftime("%Y-%m-%d"))
        R, OC = R[R.index >= args.start], OC[OC.index >= args.start]
        print(f"A 股面板 {R.shape[0]} 天 × {R.shape[1]} 只({time.time() - t0:.0f}s)", flush=True)
    us_frames: Dict[str, pd.DataFrame] = {}

    def us(t):
        if t not in us_frames:
            us_frames[t] = _cached(args.cache_dir, f"yfframe:{t}", lambda: _yf_frame(t))
        return us_frames[t]

    def us_group(tickers):
        fr = [us(t) for t in tickers]
        c = pd.concat([f["Close"].pct_change() for f in fr], axis=1).mean(axis=1).clip(-0.4, 0.4)
        o = pd.concat([f["Close"] / f["Open"] - 1 for f in fr], axis=1).mean(axis=1).clip(-0.4, 0.4)
        c, o = c[c.index >= args.start], o[o.index >= args.start]
        return c, o

    series_cache: Dict[str, Optional[pd.Series]] = {}
    groups: Dict[str, tuple] = {}
    rows, skipped = [], []
    for p in pairs:
        sid, g = p["x"], p["g"]
        meta = cfg["series"][sid]
        if sid not in series_cache:
            try:
                series_cache[sid] = load_series(meta["source"], args.gpr_file, args.cache_dir)
            except Exception as e:
                series_cache[sid] = None
                skipped.append({"series": sid, "reason": f"{type(e).__name__}: {str(e)[:120]}"})
        x = series_cache[sid]
        if x is None or x.dropna().empty:
            if not any(s["series"] == sid for s in skipped):
                skipped.append({"series": sid, "reason": "没有数据(GPR 要 --gpr-file)" if meta["source"].startswith("gpr") else "没有数据"})
            continue
        if g not in groups:
            if g.startswith("us:"):
                tk = g[3:].split(",")
                gr, goc = us_group(tk)
                if tk == ["SPY"]:
                    groups[g] = (gr, goc, None, None, len(tk), "美股(原始收益)")
                else:
                    br, boc = us_group(["SPY"])
                    groups[g] = (gr, goc, br, boc, len(tk), "美股,基准 SPY")
            elif g == "all":
                groups[g] = (R.mean(axis=1), OC.mean(axis=1), None, None, R.shape[1], "全 A 等权(原始收益)")
            else:
                kind, _, name = g.partition(":")
                M, how = a_membership(kind, name, R.index, R.columns)
                gr, goc, n = group_returns(R, OC, M)
                groups[g] = (gr, goc, R.mean(axis=1), OC.mean(axis=1), round(n, 1), how)
        gr, goc, br, boc, n, how = groups[g]
        if gr.dropna().empty:
            skipped.append({"series": sid, "group": g, "reason": "股票组为空"})
            continue
        row = {"x": sid, "x_name": meta["name"], "kind": meta["kind"], "group": g, "members": n, "membership": how,
               "expected_sign": p.get("sign", "0"),
               "full": pair_stats(x, meta["kind"], gr, goc, br, boc),
               "discovery": pair_stats(x, meta["kind"], gr, goc, br, boc, hi=split),
               "validation": pair_stats(x, meta["kind"], gr, goc, br, boc, lo=split + pd.Timedelta(days=1))}
        rows.append(row)
        print(f"  {meta['name']} → {g}  {row['full'].get('days', 0)} 天", flush=True)
    verdict(rows, args.q)

    n_tests = sum(1 for r in rows for k in ("next_open_p", "d20_p") if r.get(k) is not None)
    out = {"generated": time.strftime("%Y-%m-%d %H:%M"), "start": args.start, "split": args.split, "q": args.q,
           "n_pairs": len(rows), "n_tests_discovery": n_tests,
           "expected_false_at_p05": round(0.05 * n_tests, 1),
           "passed": [f"{r['x_name']} → {r['group']}:{','.join(r['passes'])}" for r in rows if r["passes"]],
           "rows": rows, "skipped": skipped, "seconds": round(time.time() - t0)}

    pd.set_option("display.width", 250)
    pd.set_option("display.unicode.east_asian_width", True)
    tab = pd.DataFrame([{
        "外部": r["x_name"], "股票组": r["group"], "口径": r["membership"],
        "同日": r["full"].get("same_day_corr"),
        "次日t 发现": r["discovery"].get("next_open_t"), "次日t 验证": r["validation"].get("next_open_t"), "次日q": r.get("next_open_q"),
        "20日t 发现": r["discovery"].get("d20_nw_t"), "20日t 验证": r["validation"].get("d20_nw_t"), "20日q": r.get("d20_q"),
        "通过": ",".join(r["passes"]) or "",
    } for r in rows])
    print(tab.to_string(index=False))
    print(f"\n发现段检验 {n_tests} 次,按 p<0.05 运气也会有约 {out['expected_false_at_p05']} 个;"
          f"通过(BH q<{args.q} 且验证段同向显著):{len(out['passed'])} 个")
    for s in out["passed"]:
        print("  ✓", s)
    if skipped:
        print("跳过:", json.dumps(skipped, ensure_ascii=False))
    if args.report:
        with open(args.report, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=1, default=str)
        print("报告:", args.report)
    return 0


if __name__ == "__main__":
    sys.exit(main())
