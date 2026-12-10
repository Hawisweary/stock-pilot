"""D8 长写事务汇总(只读):把 data/logs/db_long_tx.log 按起点(文件:行:函数)汇总次数、总时长、中位 / 最长,
再按天、按小时看分布;可选数后端日志里的 "database is locked" 次数。攒 1–2 周后用来定要不要拆业务库。

日志一行形如:2026-12-10 12:34:56,789 pid=123 [D8] 长写事务 7.2s(commit)起于 services/x.py:120:func
(时间是后端进程时区,即北京时间)

用法:cd backend && ../venv-quant/bin/python scripts/d8_long_tx_report.py [--since 2026-12-11] [--top 20]
      [--locked-log ../.pids/backend.log] [--report path.json]
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

LINE = re.compile(r"^(\d{4}-\d{2}-\d{2}) (\d{2}):\d{2}:\d{2}[,.]\d+ pid=(\d+) \[D8\] 长写事务 ([\d.]+)s\(([^)]*)\)起于 (.+)$")
LOCKED = re.compile(r"database is locked", re.I)
DAY = re.compile(r"(\d{4}-\d{2}-\d{2})")


def parse(lines, since: str | None = None) -> list[dict]:
    out = []
    for ln in lines:
        m = LINE.match(ln.strip())
        if not m:
            continue
        day, hour, pid, secs, how, origin = m.groups()
        if since and day < since:
            continue
        out.append({"day": day, "hour": int(hour), "pid": int(pid), "secs": float(secs), "how": how,
                    "origin": origin.strip()})
    return out


def summarize(rows: list[dict], top: int = 20) -> dict:
    if not rows:
        return {"次数": 0}
    by_origin: dict[str, list[float]] = defaultdict(list)
    how_of: dict[str, set] = defaultdict(set)
    for r in rows:
        by_origin[r["origin"]].append(r["secs"])
        how_of[r["origin"]].add(r["how"])
    origins = sorted(by_origin.items(), key=lambda kv: -sum(kv[1]))
    by_day: dict[str, list[float]] = defaultdict(list)
    by_hour: dict[int, int] = defaultdict(int)
    for r in rows:
        by_day[r["day"]].append(r["secs"])
        by_hour[r["hour"]] += 1
    secs = [r["secs"] for r in rows]
    return {
        "区间": [min(by_day), max(by_day)],
        "次数": len(rows),
        "总时长秒": round(sum(secs), 1),
        "中位秒": round(statistics.median(secs), 1),
        "最长秒": round(max(secs), 1),
        "按起点(总时长排序)": [
            {"起点": o, "次数": len(v), "总秒": round(sum(v), 1), "中位秒": round(statistics.median(v), 1),
             "最长秒": round(max(v), 1), "结束方式": sorted(how_of[o])}
            for o, v in origins[:top]
        ],
        "按天": {d: {"次数": len(v), "总秒": round(sum(v), 1), "最长秒": round(max(v), 1)} for d, v in sorted(by_day.items())},
        "按小时(北京)": {f"{h:02d}": n for h, n in sorted(by_hour.items())},
    }


def count_locked(lines, since: str | None = None) -> dict:
    per: dict[str, int] = defaultdict(int)
    for ln in lines:
        if LOCKED.search(ln):
            m = DAY.search(ln)
            d = m.group(1) if m else "无日期"
            if since and m and d < since:
                continue
            per[d] += 1
    return {"合计": sum(per.values()), "按天": dict(sorted(per.items()))}


def main(argv=None) -> int:
    import config

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--log", default=str(Path(config.DB_PATH).resolve().parent / "logs" / "db_long_tx.log"))
    ap.add_argument("--since", default=None, help="只看这天(含)以后,YYYY-MM-DD")
    ap.add_argument("--top", type=int, default=20)
    ap.add_argument("--locked-log", default=None, help="再数这个日志里的 database is locked")
    ap.add_argument("--report", default=None)
    a = ap.parse_args(argv)

    p = Path(a.log)
    if not p.exists():
        print(json.dumps({"log": str(p), "note": "日志不存在(还没有超过阈值的写事务)"}, ensure_ascii=False))
        return 0
    with p.open(encoding="utf-8", errors="replace") as f:
        out = {"log": str(p), **summarize(parse(f, a.since), a.top)}
    if a.locked_log:
        lp = Path(a.locked_log)
        if lp.exists():
            with lp.open(encoding="utf-8", errors="replace") as f:
                out["database is locked"] = count_locked(f, a.since)
        else:
            out["database is locked"] = {"note": f"{lp} 不存在"}
    text = json.dumps(out, ensure_ascii=False, indent=1)
    print(text)
    if a.report:
        Path(a.report).write_text(text, encoding="utf-8")
    print("只读:未写库")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
