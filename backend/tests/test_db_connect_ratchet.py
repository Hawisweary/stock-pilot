"""D8:services / api 里裸 sqlite3.connect 只能减不能增(新代码用 db_util.connect_db / write_tx)。"""
from __future__ import annotations

import json
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[1]


def _counts() -> dict[str, int]:
    out = {}
    for d in ("services", "api"):
        for p in sorted((ROOT / d).rglob("*.py")):
            n = len(re.findall(r"sqlite3\.connect\(", p.read_text(encoding="utf-8")))
            if n:
                out[str(p.relative_to(ROOT))] = n
    return out


def test_raw_connect_does_not_grow():
    allow = json.loads((ROOT / "tests" / "raw_connect_allowlist.json").read_text(encoding="utf-8"))["files"]
    over = {f: (n, allow.get(f, 0)) for f, n in _counts().items() if n > allow.get(f, 0)}
    assert not over, f"新增了裸 sqlite3.connect(现有, 上限):{over};请改用 db_util.connect_db / write_tx"
