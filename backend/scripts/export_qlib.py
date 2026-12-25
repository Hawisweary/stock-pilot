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
- `$change`:涨跌幅(Tushare,已按除权调整,小数);`$limit_up` / `$limit_down`:收盘涨停 / 跌停(1/0);
  `$limit_up_open` / `$limit_down_open`:开盘就涨停 / 跌停 —— 开盘成交的回测用这一对(见 services/qlib_bridge.py),
  用收盘的那对等于开盘时就知道收盘会不会封板。涨跌幅限制:主板 10%、ST 5%(2026-07-06 起 10%;namechange
  历史区间)、创业板 2020-08-24 起 20%(之前 10%)、科创板 20%、北交所 30%;上市前 5 个交易日不标(无涨跌幅限制)
- `--fin` 另加 10 个按公告日的财务因子 `$fin_roe`、`$fin_np_g` …(services/fin_factors.py 的 FACTORS):每天只用当天已公布的财报,
  所以不需要 qlib 自己的 PIT 目录和 `$$` 写法
- `--pool` 另加 `$pool`(当天在不在统一股票池,1/0)、`$ind`(当天的申万一级行业编号,没有为 -1;名称见 export_meta.json)、
  `$log_mv`(ln 总市值):自定义算子 CSRank / IndRank / Neutral …(services/qlib_ops.py)要用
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

FIELDS = ["open", "high", "low", "close", "volume", "amount", "vwap", "change", "factor", "limit_up", "limit_down",
          "limit_up_open", "limit_down_open"]
CHINEXT_20 = pd.Timestamp("2020-08-24")
ST_10 = pd.Timestamp("2026-07-06")       # 这天起主板 ST 也是 10%(同 trading_costs.yaml 的 st_as_main_since)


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
    pct[is_st & (pd.DatetimeIndex(dates) < ST_10)] = 0.05
    pct[chinext & (dates >= CHINEXT_20)] = 0.20
    pct[star] = 0.20
    pct[bj] = 0.30
    return pct


def st_mask(df: pd.DataFrame, names: pd.DataFrame) -> pd.Series:
    """df(列 ts_code、trade_date)每行当天是否 ST(namechange 区间)。names 为空时全 False。"""
    t = names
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


def build_fields(raw: pd.DataFrame, adj: pd.Series, names: pd.DataFrame) -> pd.DataFrame:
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
    pct = limit_pct(df["ts_code"], df["trade_date"], st_mask(df, names))
    nth = g.cumcount()
    pc = df["pre_close"]
    up = (pc * (1 + pct)).round(2)
    dn = (pc * (1 - pct)).round(2)
    ok = pc.notna() & (pc > 0) & (nth >= 5)
    for col, px in (("", "close"), ("_open", "open")):
        out[f"limit_up{col}"] = ((df[px] >= up - 1e-6) & ok).astype("float32")
        out[f"limit_down{col}"] = ((df[px] <= dn + 1e-6) & ok).astype("float32")
    return out


def write_instrument(feat_dir: Path, part: pd.DataFrame, cal_pos: dict, names=tuple(FIELDS)) -> tuple[str, str]:
    """一只股票的长表 → 各字段 .bin;返回 (首日, 末日)。"""
    dates = part["trade_date"]
    i0, i1 = cal_pos[dates.iloc[0]], cal_pos[dates.iloc[-1]]
    pos = dates.map(cal_pos).to_numpy() - i0
    feat_dir.mkdir(parents=True, exist_ok=True)
    for c in names:
        arr = np.full(i1 - i0 + 1, np.nan, dtype="<f4")
        arr[pos] = part[c].to_numpy(dtype="float64")
        np.hstack([[i0], arr]).astype("<f4").tofile(feat_dir / f"{c}.day.bin")
    return dates.iloc[0].strftime("%Y-%m-%d"), dates.iloc[-1].strftime("%Y-%m-%d")


def export(out: str, start=None, end=None, lib=None, chunk: int = 500, staging: str | None = None, fin: bool = False,
           pool: bool = False) -> dict:
    t0 = time.time()
    lib = lib or st.get_library(st.LIB_CN, create=False)
    from services import cn_reference as ref

    names, names_src = ref.load_names(lib, staging)
    if names_src == "none":
        print("注意:没有历史名称表,ST 股按主板 10% 标涨跌停(应为 5%)", file=sys.stderr)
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
    names_out, events = list(FIELDS), None
    if fin:
        from services import fin_factors as ff

        v = ff.load_versions(lib, staging if staging and not lib.has_symbol("fin_income") else None)
        events, names_out = ff.compute(v), names_out + list(ff.QLIB_FIELDS)
        del v
    ctx, ind_names = None, []
    if pool:
        from services import research_clean as rc

        ctx = rc.load_context(cal[0].strftime("%Y-%m-%d"), cal[-1].strftime("%Y-%m-%d"), lib=lib, staging=staging)
        ind_names = sorted(pd.unique(ctx.industry.to_numpy().ravel()[ctx.industry.notna().to_numpy().ravel()]))
        num = {n: i for i, n in enumerate(ind_names)}
        ind_no = ctx.industry.apply(lambda c: c.map(num)).fillna(-1)
        pool_panels = {"pool": ctx.pool.mask.astype("float32"), "ind": ind_no, "log_mv": ctx.log_mv}
        names_out = names_out + list(pool_panels)
    inst_lines, rows, flags = [], 0, {"limit_up": 0, "limit_down": 0}
    for k in range(0, len(codes), chunk):
        cs = codes[k:k + chunk]
        raw = st.read_panel(st.DAILY, start, end, codes=cs,
                            columns=["open", "high", "low", "close", "pre_close", "volume", "amount", "change_pct"], lib=lib)
        adj = st.read_panel(st.ADJ, start, end, codes=cs, columns=["adj_factor"], lib=lib)["adj_factor"]
        fields = build_fields(raw, adj, names)
        more = {f"fin_{k_}": p for k_, p in ff.panels(events, pd.DatetimeIndex(cal), cs).items()} if events is not None else {}
        if ctx is not None:
            more.update({k_: p.reindex(index=cal, columns=cs) for k_, p in pool_panels.items()})
        if more:
            at = (fields["trade_date"].map(cal_pos).to_numpy(int), fields["ts_code"].map({c: i for i, c in enumerate(cs)}).to_numpy(int))
            for k_, p in more.items():
                fields[k_] = p.to_numpy(float)[at]
        rows += len(fields)
        flags["limit_up"] += int(fields["limit_up"].sum())
        flags["limit_down"] += int(fields["limit_down"].sum())
        for ts, part in fields.groupby("ts_code", sort=True):
            q = qlib_code(ts)
            s, e = write_instrument(tmp / "features" / q.lower(), part, cal_pos, names_out)
            inst_lines.append(f"{q}\t{s}\t{e}")
    (tmp / "instruments" / "all.txt").write_text("\n".join(inst_lines) + "\n")
    meta = {"source": "ArcticDB cn_market daily + adj_factor + namechange", "fields": names_out,
            "calendar": [cal[0].strftime("%Y-%m-%d"), cal[-1].strftime("%Y-%m-%d")], "days": len(cal),
            "instruments": len(inst_lines), "rows": rows, "limit_flags": flags, "st_names_from": names_src, "industries": ind_names,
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
    ap.add_argument("--staging", default=None, help="ArcticDB 没有 namechange 时从这个下载目录读(如 data/staging/tushare)")
    ap.add_argument("--fin", action="store_true", help="另加按公告日的财务因子($fin_…)")
    ap.add_argument("--pool", action="store_true", help="另加股票池、行业、市值(自定义算子要用)")
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args(argv)
    lib = st.get_library(st.LIB_CN, uri=a.uri, create=False)
    if a.check:
        print(json.dumps(check(a.out, lib=lib), ensure_ascii=False))
        return 0
    print(json.dumps(export(a.out, a.start, a.end, lib=lib, staging=a.staging, fin=a.fin, pool=a.pool), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
