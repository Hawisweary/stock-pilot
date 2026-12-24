"""因子重算留底:列表 / 对比 / 退回 / 清理。会写库或删文件的都要加 --apply,不加只预览。

    python scripts/factor_snapshot.py list
    python scripts/factor_snapshot.py compare 20261224-101500-F901
    python scripts/factor_snapshot.py restore 20261224-101500-F901 [--apply]
    python scripts/factor_snapshot.py prune --days 180 [--apply]

名字以 before_ 开头的是 ArcticDB 快照(整表,如 before_factor_tech_20261224_101500),用法相同;prune 不管它们。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from db_util import connect_db  # noqa: E402
from services import factor_snapshot as fs  # noqa: E402


def _symbol(name: str) -> str:
    return re.fullmatch(rf"{fs.ARCTIC_PREFIX}(.+)_\d{{8}}_\d{{6}}", name).group(1)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("action", choices=("list", "compare", "restore", "prune"))
    ap.add_argument("name", nargs="?")
    ap.add_argument("--days", type=int, default=180)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--uri", default=None, help="ArcticDB 位置,默认 config.ARCTIC_URI")
    a = ap.parse_args(argv)
    if a.action in ("compare", "restore") and not a.name:
        ap.error("要给留底的名字(先用 list 看)")
    show = lambda x: print(json.dumps(x, ensure_ascii=False, indent=1))  # noqa: E731
    arctic = bool(a.name and a.name.startswith(fs.ARCTIC_PREFIX))
    lib = None
    if arctic or a.action == "list":
        from services import arctic_store as st

        try:
            lib = st.get_library(st.LIB_CN, uri=a.uri, create=False)
        except Exception as e:  # noqa: BLE001 —— 没有 ArcticDB 也能看 SQLite 的留底
            if arctic:
                raise
            print(f"(ArcticDB 打不开:{type(e).__name__})", file=sys.stderr)
    if arctic:
        sym = _symbol(a.name)
        show(fs.compare_symbol(lib, sym, a.name) if a.action == "compare" else fs.restore_symbol(lib, sym, a.name, a.uri, a.apply))
        return 0
    conn = connect_db(write=True) if a.action == "restore" and a.apply else connect_db(ro=True)
    try:
        if a.action == "list":
            show({"factor_values": fs.listing(conn), "arctic": sorted(s for s in lib.list_snapshots() if s.startswith(fs.ARCTIC_PREFIX)) if lib else []})
        elif a.action == "compare":
            show(fs.compare(conn, a.name))
        elif a.action == "restore":
            show(fs.restore(conn, a.name, a.apply))
        else:
            show({"older_than_days": a.days, "ids": fs.prune(conn, a.days, a.apply), "deleted": a.apply})
    finally:
        conn.close()
    if a.action in ("restore", "prune") and not a.apply:
        print("预览:什么都没改(加 --apply 才执行)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
