"""实验记录(只读):/qlib 页"实验记录""Alpha158 基线"的数据。

数据是 services/experiment_log.json,由 scripts/export_experiments.py 从开发机的实验账本导出,跟着代码走;主机没有账本。
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

PATH = Path(__file__).with_name("experiment_log.json")


@lru_cache(maxsize=1)
def load() -> dict:
    d = json.loads(PATH.read_text(encoding="utf-8"))
    vs = [v for e in d["experiments"] for v in e["variants"]]
    d["totals"] = {"experiments": len(d["experiments"]), "variants": sum(e["tried"] for e in d["experiments"]), "passed": sum(v["passed"] for v in vs)}
    return d
