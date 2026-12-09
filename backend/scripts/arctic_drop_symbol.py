#!/usr/bin/env python3
"""删掉 ArcticDB 里不再需要的留底 symbol(默认只预览,加 --apply 才删)。

用途:12/8 回算前的 SQLite 因子旧值留底 `sqlite_factor_values_20261208`(3159 万行)。
注意两点:
1. 回算后打的快照(如 `factor_tech_v2_20261208`)是整库快照,也引用着这个 symbol;
   只删 symbol 不会释放空间。--apply 会先把引用它的快照换成"同名去掉这个 symbol"的新快照
   (其它 symbol 的版本照旧),再删 symbol。
2. ArcticDB 用的是 LMDB:删掉后文件不会变小,腾出的页留给以后写入复用(之后一段时间
   data/arctic 不再涨)。要真正缩小文件得离线压缩,这里不做。

用法:
  cd backend && python scripts/arctic_drop_symbol.py --symbol sqlite_factor_values_20261208
  cd backend && python scripts/arctic_drop_symbol.py --symbol sqlite_factor_values_20261208 --apply
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from services import arctic_store as st  # noqa: E402


def referencing_snapshots(lib, symbol: str) -> dict[str, int]:
    """引用这个 symbol 的快照 → 被引用的版本号。"""
    out: dict[str, int] = {}
    for snap in lib.list_snapshots():
        if symbol in lib.list_symbols(snapshot_name=snap):
            out[snap] = int(lib.read_metadata(symbol, as_of=snap).version)
    return out


def plan(lib, symbol: str) -> dict:
    if not lib.has_symbol(symbol):
        return {"symbol": symbol, "exists": False}
    desc = lib.get_description(symbol)
    return {"symbol": symbol, "exists": True, "rows": int(desc.row_count),
            "versions": len(lib.list_versions(symbol)), "snapshots": referencing_snapshots(lib, symbol)}


def apply(lib, symbol: str, p: dict) -> dict:
    redone = []
    for snap in p["snapshots"]:
        keep = {s: int(lib.read_metadata(s, as_of=snap).version)
                for s in lib.list_symbols(snapshot_name=snap) if s != symbol}
        meta = lib.list_snapshots().get(snap)
        lib.delete_snapshot(snap)
        lib.snapshot(snap, metadata=meta, versions=keep)
        redone.append({"snapshot": snap, "symbols_kept": len(keep)})
    lib.delete(symbol)
    return {"deleted": symbol, "snapshots_redone": redone, "exists_after": lib.has_symbol(symbol)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--symbol", required=True)
    ap.add_argument("--uri", default=None)
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args(argv)
    lib = st.get_library(st.LIB_CN, uri=args.uri, create=False)
    p = plan(lib, args.symbol)
    print(json.dumps(p, ensure_ascii=False))
    if not p.get("exists"):
        return 0
    if not args.apply:
        print("预览:未删除(加 --apply 才删)")
        return 0
    print(json.dumps(apply(lib, args.symbol, p), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
