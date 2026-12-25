"""美股的 qlib Alpha158 特征(D1 第三批)。行情 → qlib 数据目录 → 157 个特征。只读行情库,只写给定目录。

美股日线没有成交均价,去掉 VWAP0,剩 157 个。价格后复权(该股第一天 = 原始价),成交量反向折算,同 qlib 口径。
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

FIELDS = ("open", "high", "low", "close", "volume")


def expressions() -> tuple[list[str], list[str]]:
    from qlib.contrib.data.loader import Alpha158DL

    f, n = Alpha158DL.get_feature_config()
    keep = [i for i, x in enumerate(f) if "$vwap" not in x]
    return [f[i] for i in keep], [n[i] for i in keep]


def export(lib, out: Path, end, start="2015-01-01") -> int:
    """→ 股票数。写 qlib 的 .bin:[首日在日历里的位置, 逐日的值…],没行情的日子是 NaN。"""
    from services import arctic_store as st

    d = st.read_panel(st.DAILY, start, end, columns=list(FIELDS), lib=lib)
    d = d[d["close"] > 0]
    f = st.read_panel(st.ADJ, start, end, lib=lib)["adj_factor"].reindex(d.index)
    f = f / f.groupby(level=1).transform("first")
    x = pd.DataFrame({c: d[c] / f if c == "volume" else d[c] * f for c in FIELDS})
    cal = x.index.get_level_values(0).unique().sort_values()
    out = Path(out)
    (out / "calendars").mkdir(parents=True, exist_ok=True)
    (out / "instruments").mkdir(exist_ok=True)
    (out / "calendars" / "day.txt").write_text("\n".join(f"{t:%Y-%m-%d}" for t in cal) + "\n")
    lines = []
    for code, g in x.groupby(level=1):
        pos = cal.get_indexer(g.index.get_level_values(0))
        dst = out / "features" / code.lower()
        dst.mkdir(parents=True, exist_ok=True)
        for c in FIELDS:
            a = np.full(pos[-1] - pos[0] + 1, np.nan, "<f4")
            a[pos - pos[0]] = g[c].to_numpy()
            np.hstack([[pos[0]], a]).astype("<f4").tofile(dst / f"{c}.day.bin")
        lines.append(f"{code}\t{cal[pos[0]]:%Y-%m-%d}\t{cal[pos[-1]]:%Y-%m-%d}")
    (out / "instruments" / "all.txt").write_text("\n".join(lines) + "\n")
    return len(lines)


def compute(codes: list[str], start: str, end: str) -> pd.DataFrame:
    """先 qlib_bridge.init(目录)。→ 索引(日期, 代码)、157 列 float32。"""
    from qlib.data import D

    fields, names = expressions()
    f = D.features(list(codes), fields, start, end)
    f.columns = names
    f = f.astype("float32").replace([np.inf, -np.inf], np.nan)
    f.index = pd.MultiIndex.from_arrays([f.index.get_level_values(1), f.index.get_level_values(0)], names=["trade_date", "ts_code"])
    return f
