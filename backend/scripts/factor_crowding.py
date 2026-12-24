#!/usr/bin/env python3
"""D13:重算因子拥挤度 → data/cache/factor_crowding.json(只读行情库,不写数据库)。周度任务会调。

    cd backend && ../venv-quant/bin/python scripts/factor_crowding.py [--staging DIR] [--out PATH]
"""
import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

if __name__ == "__main__":
    from services import factor_crowding as fc

    ap = argparse.ArgumentParser()
    ap.add_argument("--staging")
    ap.add_argument("--out")
    a = ap.parse_args()
    t = time.time()
    r = fc.refresh(staging=a.staging, path=a.out)
    print(json.dumps({"as_of": r["as_of"], "weeks": r["weeks"], "scores": {f["name"]: f["score"] for f in r["factors"]},
                      "seconds": round(time.time() - t)}, ensure_ascii=False))
