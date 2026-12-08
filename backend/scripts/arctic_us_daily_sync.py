"""美股每日把新交易日追加进 ArcticDB `us_market`(D1 / D7 双写)—— 只写 ArcticDB,不写 us.db,不改读取方。

    python scripts/arctic_us_daily_sync.py              # 美股每日任务里调用(us_sync 之后)
    python scripts/arctic_us_daily_sync.py --dry-run    # 只下载、算,不写

以前 `us_market` 只有 12/4 导入的一次性快照,之后的日线只进了 us.db(没有分红 / 拆股,算不了复权因子)。
这里对现在在册的标普 500 成分股,用 yfinance 拉最近 WINDOW_DAYS 天(auto_adjust=False,带分红 / 拆股):
- 按窗口内的拆股还原当时的原始价 / 股数 / 每股分红(同 arctic_import_us.load_yf),去掉坏行和无成交照抄行
- 复权因子接着库里每只股票最后一个因子往下乘(同 arctic_import_us.adj_factor 的规则)
- 只追加库里末日之后的交易日;某天拿到数据的成分股不到 MIN_RATIO 就先不写(数据可能没发全),下次再补
ArcticDB 库目录或 us_market 不存在时跳过(返回 0)。最后一行输出一行 JSON 摘要。
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
from datetime import timedelta

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import config  # noqa: E402
from scripts.arctic_daily_sync import arctic_dir  # noqa: E402
from scripts.arctic_import_us import COLS, MAX_PRICE, PRICE, UNIVERSE, drop_stale, yf_symbol  # noqa: E402
from services import arctic_store as st  # noqa: E402

WINDOW_DAYS = 14
MIN_RATIO = 0.9


def yf_download(tickers: list[str], start: str) -> pd.DataFrame:
    import warnings

    import yfinance as yf

    warnings.filterwarnings("ignore")
    return yf.download(tickers, start=start, progress=False, auto_adjust=False, actions=True,
                       threads=True, group_by="ticker")


def raw_frame(sub: pd.DataFrame) -> pd.DataFrame:
    """yfinance 一只股票的窗口(auto_adjust=False + actions)→ 当时的原始价 / 股数 / 每股分红 / 拆股比例。"""
    d = sub.copy()
    d.index = pd.to_datetime(d.index).tz_localize(None).normalize()
    d = d[~d.index.duplicated(keep="last")].sort_index()
    r = d.get("Stock Splits", pd.Series(0.0, index=d.index)).fillna(0).astype(float)
    r = r.where(r > 0, 1.0)
    fut = r[::-1].cumprod()[::-1] / r
    out = pd.DataFrame(index=d.index)
    for c in PRICE:
        out[c] = d[c.capitalize()].astype(float) * fut
    out["volume"] = d["Volume"].astype(float) / fut
    out["dividend"] = d.get("Dividends", pd.Series(0.0, index=d.index)).fillna(0).astype(float) * fut
    out["split"] = r
    out["adj_src"] = d["Adj Close"].astype(float)
    bad = out["close"].isna() | (out["close"] <= 0) | (out["close"] > MAX_PRICE)
    return drop_stale(out[~bad])


def chain_factor(prev_close: float, prev_factor: float, new: pd.DataFrame) -> pd.Series:
    """接着上一天(收盘 prev_close、因子 prev_factor)往下算新日子的后复权因子。"""
    f, pc_raw, out = prev_factor, prev_close, []
    for _, r in new.iterrows():
        spl, div = float(r["split"]), float(r["dividend"])
        pc = pc_raw / spl if pc_raw == pc_raw else np.nan
        step = spl * pc / (pc - div) if (div > 0 and pc == pc and pc > div) else spl
        f *= step
        out.append(f)
        pc_raw = float(r["close"])
    return pd.Series(out, index=new.index)


def update(lib, uri=None, dry_run: bool = False, download=yf_download) -> dict:
    t0 = time.time()
    if not lib.has_symbol(st.DAILY) or not lib.has_symbol(UNIVERSE):
        return {"skipped": "us_market 里没有 daily / universe"}
    uni = lib.read(UNIVERSE).data
    insts = sorted(set(uni.loc[uni["end"].astype(str).isin(["", "None", "nan"]), "instrument"]))
    last = st.last_date(st.DAILY, lib)
    start = (last - timedelta(days=WINDOW_DAYS)).strftime("%Y-%m-%d")
    tick = {yf_symbol(i): i for i in insts}
    raw = download(list(tick), start)
    prev = st.read_panel(st.DAILY, last - timedelta(days=WINDOW_DAYS + 10), last, columns=["close"], lib=lib)["close"]
    prevf = st.read_panel(st.ADJ, last - timedelta(days=WINDOW_DAYS + 10), last, columns=["adj_factor"], lib=lib)["adj_factor"]
    daily, adj, got = [], [], {}
    multi = getattr(raw.columns, "nlevels", 1) > 1
    for y, inst in tick.items():
        try:
            sub = raw[y] if multi else raw
        except (KeyError, TypeError):
            continue
        if sub is None or sub.empty or "Close" not in sub:
            continue
        df = raw_frame(sub.dropna(how="all"))
        new = df[df.index > last]
        if new.empty:
            continue
        try:
            pc = prev.xs(inst, level="ts_code").sort_index()
            pf = prevf.xs(inst, level="ts_code").sort_index()
        except KeyError:
            continue                                   # 库里没有这只的历史(新进成分):等下次整表导入
        f = chain_factor(float(pc.iloc[-1]), float(pf.iloc[-1]), new)
        key = pd.MultiIndex.from_arrays([new.index, [inst] * len(new)], names=st.INDEX)
        daily.append(pd.DataFrame(new[COLS].to_numpy(dtype="float64"), index=key, columns=COLS))
        adj.append(pd.DataFrame({"adj_factor": f.to_numpy(), "adj_src": new["adj_src"].to_numpy(),
                                 "src": [f"yf:{y}"] * len(new)}, index=key))
        for d in new.index:
            got[d] = got.get(d, 0) + 1
    need = max(1, math.ceil(len(insts) * MIN_RATIO))
    short = {d.strftime("%Y-%m-%d"): got[d] for d in sorted(got) if got[d] < need}
    # 只写连续的完整日子:中间某天没发全,后面的也先不写(保持按日期追加)
    keep = []
    for d in sorted(got):
        if got[d] < need:
            break
        keep.append(d)
    out = {"last_before": str(last.date()), "members": len(insts), "need_per_day": need,
           "days": [d.strftime("%Y-%m-%d") for d in keep], "rows_by_day": {d.strftime("%Y-%m-%d"): got[d] for d in keep},
           "short": short}
    if keep and not dry_run:
        dd = pd.concat(daily).sort_index()
        aa = pd.concat(adj).sort_index()
        dd = dd[dd.index.get_level_values(0).isin(keep)]
        aa = aa[aa.index.get_level_values(0).isin(keep)]
        with st.writer_lock(st.DAILY, st.LIB_US, uri):
            if st.last_date(st.DAILY, lib) != last:
                return {**out, "appended_days": 0, "note": "已被其他进程更新"}
            lib.append(st.DAILY, dd, prune_previous_versions=True)
            lib.append(st.ADJ, aa, prune_previous_versions=True)
    out["appended_days"] = 0 if dry_run else len(keep)
    out["secs"] = round(time.time() - t0, 1)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--uri", default=None)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    uri = a.uri or config.ARCTIC_URI
    p = arctic_dir(uri)
    if p is not None and not p.exists():
        print(json.dumps({"skipped": "没有 ArcticDB 库目录"}, ensure_ascii=False))
        return 0
    try:
        lib = st.get_library(st.LIB_US, uri=uri, create=False)
    except Exception:  # noqa: BLE001
        print(json.dumps({"skipped": "没有 us_market 库"}, ensure_ascii=False))
        return 0
    print(json.dumps(update(lib, uri=uri, dry_run=a.dry_run), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
