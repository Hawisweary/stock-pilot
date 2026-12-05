"""ArcticDB A 股日线 → qlib 0.9.7 数据目录(D12 第三部分第 2 步)。只读 ArcticDB,只写输出目录,不进任何流程。

    python scripts/export_qlib.py                                   # 默认 data/qlib_data/cn,2015 年起全部
    python scripts/export_qlib.py --out /tmp/q --start 2024-01-01   # 试导一段
    python scripts/export_qlib.py --check --out data/qlib_data/cn   # 只读:用 qlib 读回抽查

不经过 CSV + dump_bin.py(它不在 pip 包里),直接写 qlib 的 .bin:每个文件 = [首日在日历里的位置, 逐交易日的值…],
float32 小端,停牌日为 NaN(不用前值填充);目录布局同 qlib(calendars/day.txt、instruments/all.txt、
features/<sh600519>/<字段>.day.bin)。

字段(同 qlib 中国区数据口径):
- `$open/$high/$low/$close`:复权价 = 原始价 × `$factor`;`$factor` = 复权因子 / 该股第一天的复权因子
  (第一天复权价 = 原始价;Exchange 用它换算交易单位)
- `$volume`:复权股数 = 原始股数 / `$factor`;`$amount`:成交额(元,原样);`$vwap` = 成交额 / 原始股数 × `$factor`
- `$change`:涨跌幅(Tushare,已按除权调整,小数);`$limit_up` / `$limit_down`:收盘涨停 / 跌停(1/0),
  给 `Exchange(limit_threshold=("$limit_up==1", "$limit_down==1"))` 用。涨跌幅限制:主板 10%、ST 5%(namechange
  历史区间)、创业板 2020-08-24 起 20%(之前 10%)、科创板 20%、北交所 30%;上市前 5 个交易日不标(无涨跌幅限制)
股票池 `all`:ArcticDB 里全部股票(含已退市),起止日 = 该股在库里第一天 / 最后一天。

开发机 2024 年起(706 天、5686 只)导出 10 秒;qlib 读回复权价和 ArcticDB 后复权价比值恒定;
Alpha158(50 只、1 年)1.8 秒、非空 99.7%。**macOS 上 qlib.init 要用 kernels=1**,多进程会卡住不返回。
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import config  # noqa: E402
from services import arctic_store as st  # noqa: E402

FIELDS = ["open", "high", "low", "close", "volume", "amount", "vwap", "change", "factor", "limit_up", "limit_down"]
CHINEXT_20 = pd.Timestamp("2020-08-24")


def qlib_code(ts_code: str) -> str:
    """600519.SH → SH600519;830001.BJ → BJ830001。"""
    code, ex = ts_code.split(".")
    return f"{ex}{code}"


def limit_pct(ts_codes: pd.Series, dates: pd.Series, is_st: pd.Series) -> pd.Series:
    """每行的涨跌幅限制(小数)。"""
    code = ts_codes.str[:6]
    ex = ts_codes.str[-2:]
    star = code.str.startswith("688")
    chinext = code.str.startswith(("300", "301"))
    bj = ex.eq("BJ")
    pct = pd.Series(0.10, index=ts_codes.index)
    pct[is_st] = 0.05
    pct[chinext & (dates >= CHINEXT_20)] = 0.20
    pct[star] = 0.20
    pct[bj] = 0.30
    return pct


def st_mask(df: pd.DataFrame, lib) -> pd.Series:
    """df(列 ts_code、trade_date)每行当天是否 ST(namechange 区间)。没有 namechange 表时全 False。"""
    from services import cn_reference as ref

    t = ref._table(ref.NAMECHANGE, lib)
    out = pd.Series(False, index=df.index)
    if t.empty:
        return out
    t = t[t["is_st"] & t["ts_code"].isin(df["ts_code"].unique())]
    if t.empty:
        return out
    idx = df.groupby("ts_code").indices
    dates = df["trade_date"].to_numpy()
    hit = np.zeros(len(df), dtype=bool)
    for r in t.itertuples():
        rows = idx.get(r.ts_code)
        if rows is None:
            continue
        d = dates[rows]
        m = np.ones(len(rows), dtype=bool)
        if pd.notna(r.start_date):
            m &= d >= np.datetime64(r.start_date)
        if pd.notna(r.end_date):
            m &= d <= np.datetime64(r.end_date)
        hit[rows[m]] = True
    return pd.Series(hit, index=df.index)


def build_fields(raw: pd.DataFrame, adj: pd.Series, lib) -> pd.DataFrame:
    """一批股票的日线(索引 trade_date, ts_code)→ qlib 字段长表(列 ts_code、trade_date、FIELDS)。"""
    df = raw.join(adj.rename("adj"), how="left").reset_index().sort_values(["ts_code", "trade_date"])
    df = df[df["close"].notna() & df["adj"].notna()].reset_index(drop=True)
    g = df.groupby("ts_code", sort=False)
    f = df["adj"] / g["adj"].transform("first")
    out = pd.DataFrame({"ts_code": df["ts_code"], "trade_date": df["trade_date"]})
    for c in ("open", "high", "low", "close"):
        out[c] = df[c] * f
    vol = df["volume"]
    out["volume"] = vol / f
    out["amount"] = df["amount"]
    out["vwap"] = (df["amount"] / vol.where(vol > 0)) * f
    out["change"] = df["change_pct"] / 100.0
    out["factor"] = f
    pct = limit_pct(df["ts_code"], df["trade_date"], st_mask(df, lib))
    nth = g.cumcount()
    pc = df["pre_close"]
    up = (pc * (1 + pct)).round(2)
    dn = (pc * (1 - pct)).round(2)
    ok = pc.notna() & (pc > 0) & (nth >= 5)
    out["limit_up"] = ((df["close"] >= up - 1e-6) & ok).astype("float32")
    out["limit_down"] = ((df["close"] <= dn + 1e-6) & ok).astype("float32")
    return out


def write_instrument(feat_dir: Path, part: pd.DataFrame, cal_pos: dict) -> tuple[str, str]:
    """一只股票的长表 → 各字段 .bin;返回 (首日, 末日)。"""
    dates = part["trade_date"]
    i0, i1 = cal_pos[dates.iloc[0]], cal_pos[dates.iloc[-1]]
    pos = dates.map(cal_pos).to_numpy() - i0
    feat_dir.mkdir(parents=True, exist_ok=True)
    for c in FIELDS:
        arr = np.full(i1 - i0 + 1, np.nan, dtype="<f4")
        arr[pos] = part[c].to_numpy(dtype="float64")
        np.hstack([[i0], arr]).astype("<f4").tofile(feat_dir / f"{c}.day.bin")
    return dates.iloc[0].strftime("%Y-%m-%d"), dates.iloc[-1].strftime("%Y-%m-%d")


def export(out: str, start=None, end=None, lib=None, chunk: int = 500) -> dict:
    t0 = time.time()
    lib = lib or st.get_library(st.LIB_CN, create=False)
    outp = Path(out)
    tmp = outp.with_name(outp.name + ".tmp")
    if tmp.exists():
        shutil.rmtree(tmp)
    (tmp / "calendars").mkdir(parents=True)
    (tmp / "instruments").mkdir()
    closes = st.read_panel(st.DAILY, start, end, columns=["close"], lib=lib)
    cal = sorted(closes.index.get_level_values(0).unique())
    codes = sorted(closes.index.get_level_values(1).unique())
    del closes
    cal_pos = {d: i for i, d in enumerate(cal)}
    (tmp / "calendars" / "day.txt").write_text("\n".join(d.strftime("%Y-%m-%d") for d in cal) + "\n")
    inst_lines, rows, flags = [], 0, {"limit_up": 0, "limit_down": 0}
    for k in range(0, len(codes), chunk):
        cs = codes[k:k + chunk]
        raw = st.read_panel(st.DAILY, start, end, codes=cs,
                            columns=["open", "high", "low", "close", "pre_close", "volume", "amount", "change_pct"], lib=lib)
        adj = st.read_panel(st.ADJ, start, end, codes=cs, columns=["adj_factor"], lib=lib)["adj_factor"]
        fields = build_fields(raw, adj, lib)
        rows += len(fields)
        flags["limit_up"] += int(fields["limit_up"].sum())
        flags["limit_down"] += int(fields["limit_down"].sum())
        for ts, part in fields.groupby("ts_code", sort=True):
            q = qlib_code(ts)
            s, e = write_instrument(tmp / "features" / q.lower(), part, cal_pos)
            inst_lines.append(f"{q}\t{s}\t{e}")
    (tmp / "instruments" / "all.txt").write_text("\n".join(inst_lines) + "\n")
    meta = {"source": "ArcticDB cn_market daily + adj_factor + namechange", "fields": FIELDS,
            "calendar": [cal[0].strftime("%Y-%m-%d"), cal[-1].strftime("%Y-%m-%d")], "days": len(cal),
            "instruments": len(inst_lines), "rows": rows, "limit_flags": flags,
            "exported_at": pd.Timestamp.now(tz="Asia/Shanghai").isoformat(timespec="seconds")}
    (tmp / "export_meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1))
    if outp.exists():
        shutil.rmtree(outp)
    tmp.rename(outp)                     # 写完再整体换上,读的人不会看到半成品
    meta["secs"] = round(time.time() - t0, 1)
    return meta


def check(out: str, code: str = "SH600519", lib=None) -> dict:
    """用 qlib 读回一只股票,和 ArcticDB 后复权价比(比值应为常数)。"""
    import qlib
    from qlib.data import D

    qlib.init(provider_uri=out, region="cn", kernels=1)
    lib = lib or st.get_library(st.LIB_CN, create=False)
    df = D.features([code], ["$close", "$factor", "$volume", "$limit_up"], freq="day")
    df = df.droplevel(0)
    ts = f"{code[2:]}.{code[:2]}"
    h = st.read_daily(codes=[ts], columns=["close"], adjust="hfq", lib=lib)["close"].droplevel(1)
    j = pd.concat([df["$close"], h], axis=1, keys=["q", "h"]).dropna()
    r = j["q"] / j["h"]
    return {"code": code, "rows": len(df), "range": [str(df.index.min().date()), str(df.index.max().date())],
            "ratio_disp": float(r.max() / r.min() - 1) if len(r) else None,
            "limit_up_days": int(df["$limit_up"].sum()),
            "instruments": len(D.list_instruments(D.instruments("all"), as_list=True))}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", default=os.path.join(os.path.dirname(config.BASE_DIR), "data", "qlib_data", "cn"))
    ap.add_argument("--start", default=None)
    ap.add_argument("--end", default=None)
    ap.add_argument("--uri", default=None)
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args(argv)
    lib = st.get_library(st.LIB_CN, uri=a.uri, create=False)
    if a.check:
        print(json.dumps(check(a.out, lib=lib), ensure_ascii=False))
        return 0
    print(json.dumps(export(a.out, a.start, a.end, lib=lib), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
