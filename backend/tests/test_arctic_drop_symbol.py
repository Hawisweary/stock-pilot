"""arctic_drop_symbol:删留底 symbol 时把引用它的快照换成去掉它的同名快照。临时 LMDB。"""
import os
import sys

import pandas as pd
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

pytest.importorskip("arcticdb")

from scripts.arctic_drop_symbol import apply, plan  # noqa: E402


def test_drop_symbol_and_redo_snapshot(tmp_path):
    import arcticdb as adb

    lib = adb.Arctic(f"lmdb://{tmp_path / 'a'}").get_library("cn", create_if_missing=True)
    df = pd.DataFrame({"x": [1.0, 2.0]}, index=pd.date_range("2026-12-01", periods=2))
    lib.write("factor_tech", df)
    lib.write("factor_tech", df * 2)          # 版本 1
    lib.write("sqlite_bak", df)
    lib.snapshot("snap1", metadata={"m": 1})
    p = plan(lib, "sqlite_bak")
    assert p["exists"] and p["rows"] == 2 and p["snapshots"] == {"snap1": 0}
    r = apply(lib, "sqlite_bak", p)
    assert r["exists_after"] is False and r["snapshots_redone"] == [{"snapshot": "snap1", "symbols_kept": 1}]
    assert lib.list_symbols(snapshot_name="snap1") == ["factor_tech"]
    assert lib.read("factor_tech", as_of="snap1").data["x"].tolist() == [2.0, 4.0]
    assert lib.list_snapshots()["snap1"] == {"m": 1}
    assert plan(lib, "sqlite_bak") == {"symbol": "sqlite_bak", "exists": False}
