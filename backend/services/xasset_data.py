"""D30 跨资产外部序列读取(研究脚本 scripts/xasset_linkage_study.py 和跨资产页面 services/xasset_service.py 共用)。

来源说明见 backend/xasset_map.yaml。数据只能自用,不能再分发。
"""
from __future__ import annotations

import os
import pickle
import time
from typing import Callable, Optional

import pandas as pd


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
