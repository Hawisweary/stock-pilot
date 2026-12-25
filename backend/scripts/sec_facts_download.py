#!/usr/bin/env python3
"""从 SEC 下载美股研究池的财报数据(companyfacts)和公司信息(submissions),存成 gz 原文。只下载,不写库。

    python scripts/sec_facts_download.py --uri lmdb://<美股库> [--out data/staging/us/sec] [--env-file backend/.env] [--refresh]

已下过的跳过,断了重跑即可;--refresh 全部重下。需要 SEC_USER_AGENT(带联系邮箱)。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import config  # noqa: E402
from services import us_sec as sec  # noqa: E402

KINDS = {"facts": sec.FACTS_URL, "submissions": sec.SUBMISSIONS_URL}


def run(instruments, out: Path, client: sec.Client, refresh: bool = False, workers: int = 8) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    tick = client.get(sec.TICKERS_URL)
    (out / "company_tickers.json").write_bytes(tick)
    cm = sec.cik_map(instruments, tick)
    (out / "cik_map.json").write_text(json.dumps(cm, indent=0) + "\n")
    jobs = [(k, c) for k in KINDS for c in sorted({c for v in cm.values() for c in v})]
    todo = [(k, c) for k, c in jobs if refresh or not (out / k / f"{c:010d}.json.gz").exists()]
    res = {"instruments": len(instruments), "mapped": len(cm), "unmapped": sorted(set(instruments) - set(cm)), "files": len(jobs),
           "downloaded": 0, "not_found": [], "failed": []}
    t0 = time.time()

    def one(job):
        k, c = job
        try:
            raw = client.get(KINDS[k].format(c))
            if raw is None:
                return "not_found", job
            sec.save_gz(out / k / f"{c:010d}.json.gz", raw)
            return "downloaded", job
        except Exception as e:  # 单个失败不影响其他,重跑会补
            return "failed", (*job, str(e)[-40:])

    with ThreadPoolExecutor(workers) as ex:
        for n, (st, job) in enumerate(ex.map(one, todo), 1):
            if st == "downloaded":
                res[st] += 1
            else:
                res[st].append(job)
            if n % 100 == 0:
                print(f"{n}/{len(todo)} · {time.time() - t0:.0f}s · 失败 {len(res['failed'])}", flush=True)
    res["secs"] = round(time.time() - t0)
    return res


def main(argv=None) -> int:
    from services import arctic_store as st

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--uri")
    ap.add_argument("--out", type=Path, default=Path(config.DATA_DIR) / "staging" / "us" / "sec")
    ap.add_argument("--env-file", type=Path, default=Path(config.BASE_DIR) / ".env")
    ap.add_argument("--refresh", action="store_true")
    a = ap.parse_args(argv)
    u = st.get_library(st.LIB_US, uri=a.uri, create=False).read("universe").data
    r = run(sorted(u["instrument"].unique()), a.out, sec.Client(sec.user_agent(a.env_file)), a.refresh)
    print(json.dumps(r, ensure_ascii=False))
    return 1 if r["failed"] else 0


if __name__ == "__main__":
    sys.exit(main())
