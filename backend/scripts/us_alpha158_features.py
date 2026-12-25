#!/usr/bin/env python3
"""算美股 Alpha158 特征,存 <out>/feat/part_xx.parquet(只留股票池里的行,到 2025-06-30)。只读行情库。

    python scripts/us_alpha158_features.py --uri lmdb://<美股库> --out data/experiments/us_alpha158 [--workers 5]
    python scripts/us_alpha158_features.py … --check       # 只给截到某天的行情重算,和存盘的逐个比(查偷看未来)

qlib 自带的多进程在 macOS 会卡死,所以开几个独立进程各算几批。
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from services import arctic_store as st  # noqa: E402
from services import qlib_bridge, us_alpha158 as ua, us_factors as uf  # noqa: E402

START, END, CHUNK, CHECK_DAYS = "2016-01-01", "2025-06-30", 45, ("2020-03-18", "2024-02-06")


def work(out: Path, k: int, n: int) -> None:
    qlib_bridge.init(str(out / "qlib"))
    pool = pd.read_parquet(out / "pool.parquet")
    codes = [c for c in pool if pool[c].any()]
    for i in range(k, -(-len(codes) // CHUNK), n):
        cs, dst = codes[i * CHUNK:(i + 1) * CHUNK], out / "feat" / f"part_{i:02d}.parquet"
        if dst.exists():
            continue
        keep = pool[cs].stack()
        f = ua.compute(cs, START, END)
        f[f.index.isin(keep[keep].index)].sort_index().to_parquet(dst.with_suffix(".tmp"))
        dst.with_suffix(".tmp").rename(dst)


def check(out: Path, uri: str) -> int:
    bad = total = 0
    for d in CHECK_DAYS:
        f = pd.concat([pd.read_parquet(p, filters=[("trade_date", "==", pd.Timestamp(d))]) for p in sorted((out / "feat").glob("part_*.parquet"))[::4]])
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run([sys.executable, __file__, "--uri", uri, "--out", tmp, "--recompute", d, *f.index.get_level_values(1)], check=True)
            g = pd.read_parquet(Path(tmp) / "x.parquet")
        diff = ~np.isclose(f.to_numpy(), g.reindex(f.index)[f.columns].to_numpy(), rtol=1e-3, atol=1e-5, equal_nan=True)
        bad, total = bad + int(diff.sum()), total + diff.size
        print(d, len(f), "只,不同", int(diff.sum()), "/", diff.size, f.columns[diff.any(axis=0)].tolist()[:10], flush=True)
    print("通过" if not bad else f"没通过 {bad}/{total}")
    return int(bad > 0)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--uri", required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--workers", type=int, default=5)
    ap.add_argument("--part", type=int)
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--recompute", nargs="+", help=argparse.SUPPRESS)
    a = ap.parse_args()
    if a.part is not None:
        work(a.out, a.part, a.workers)
        return 0
    if a.check:
        return check(a.out, a.uri)
    lib = st.get_library(st.LIB_US, uri=a.uri, create=False)
    if a.recompute:
        d, *codes = a.recompute
        ua.export(lib, a.out / "q", d)
        qlib_bridge.init(str(a.out / "q"))
        ua.compute(codes, d, d).to_parquet(a.out / "x.parquet")
        return 0
    t = time.time()
    (a.out / "feat").mkdir(parents=True, exist_ok=True)
    print("导出", ua.export(lib, a.out / "qlib", END), "只", f"{time.time() - t:.0f}s", flush=True)
    uf.pool(uf.load("2015-01-01", END, lib)).loc[START:].to_parquet(a.out / "pool.parquet")
    ps = [subprocess.Popen([sys.executable, __file__, "--uri", a.uri, "--out", str(a.out), "--workers", str(a.workers), "--part", str(i)]) for i in range(a.workers)]
    codes = [p.wait() for p in ps]
    print("完成" if not any(codes) else f"有进程失败 {codes}", len(list((a.out / "feat").glob("part_*.parquet"))), "批", f"{time.time() - t:.0f}s")
    return int(any(codes))


if __name__ == "__main__":
    sys.exit(main())
