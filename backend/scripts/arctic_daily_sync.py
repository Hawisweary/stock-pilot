"""每日把 Tushare 日线追加进 ArcticDB(D7 双写第一步)—— 只写 ArcticDB,不改任何读取方,不写 SQLite。

    python scripts/arctic_daily_sync.py                 # 每日任务里调用:补最近 10 个交易日里还没有的
    python scripts/arctic_daily_sync.py --lookback 30   # 停了几天后多往回看
    python scripts/arctic_daily_sync.py --dry-run       # 只看要补哪些天,不调接口、不写库

步骤:
1. 刷新交易日历和股票列表(4 次请求,写 data/staging/tushare/)
2. 最近 lookback 个交易日里缺的 daily / adj_factor / daily_basic 原始文件,逐天下载(每天每类 1 次请求);
   行数不到前一交易日 90% 的不落文件(当天可能还没发全),下次再取
3. 这些天里 ArcticDB 还没有的,按天导入(arctic_import_staging.import_set,追加 / 补洞,带 writer_lock)

ArcticDB 库目录不存在时直接跳过(返回 0),所以没装 ArcticDB 的机器上调用也不会失败。
最后一行输出一行 JSON 摘要(每日任务日志用)。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import config  # noqa: E402
from services import arctic_store as st  # noqa: E402

MIN_RATIO = 0.9


def arctic_dir(uri: str) -> Path | None:
    """lmdb://<路径>?… → 路径;不是 lmdb 返回 None(不检查)。"""
    if not uri.startswith("lmdb://"):
        return None
    return Path(uri[len("lmdb://"):].split("?", 1)[0])


def main(argv=None) -> int:
    import arctic_import_staging as imp  # 同目录脚本
    import stage3_download as d3

    ap = argparse.ArgumentParser()
    ap.add_argument("--end", help="YYYYMMDD,默认最近一个行情完整的交易日(config.latest_trading_date)")
    ap.add_argument("--lookback", type=int, default=10, help="往回看几个交易日")
    ap.add_argument("--staging", default=str(imp.DEFAULT_STAGING))
    ap.add_argument("--uri", default=None, help="默认 config.ARCTIC_URI")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)

    t0 = time.time()
    uri = args.uri or config.ARCTIC_URI
    d = arctic_dir(uri)
    if d is not None and not d.exists():
        print(json.dumps({"skipped": f"没有 ArcticDB 库目录 {d}"}, ensure_ascii=False))
        return 0
    staging = Path(args.staging)
    end = args.end or config.latest_trading_date().replace("-", "")
    lib = st.get_library(st.LIB_CN, uri=uri, create=False)

    if args.dry_run:
        days = d3.trading_days(staging, "20150101", end)[-args.lookback:]
        have = {s: imp.stored_days(s, lib) for s in imp.SETS}
        todo = {s: [x for x in days if x not in have[s]] for s in imp.SETS}
        print(json.dumps({"dry_run": True, "days": [days[0], days[-1]] if days else [], "todo": todo}, ensure_ascii=False))
        return 0

    from services.tushare_adapter import _pro

    pro = _pro()
    d3.download_static(pro, staging, end, respect=False)  # 在每日任务里跑:不能避让调度(会等自己)
    days = d3.trading_days(staging, "20150101", end)[-args.lookback:]
    if not days:
        print(json.dumps({"error": "交易日历为空"}, ensure_ascii=False))
        return 1
    dl = d3.download_daily(pro, staging, days, respect=False, min_ratio=MIN_RATIO)
    res = {}
    for name in imp.SETS:
        r = imp.import_set(name, staging, lib, start=days[0], end=days[-1], uri=args.uri)
        res[name] = {"written_days": r["written_days"], "appended": r["appended_days"],
                     "replaced": r["replaced_days"], "rows": r["rows"]}
    last = {name: (str(t.date()) if (t := st.last_date(name, lib)) is not None else None) for name in imp.SETS}
    summary = {
        "range": [days[0], days[-1]],
        "downloaded": {k: v["written"] for k, v in dl.items()},
        "empty": {k: v["empty"] for k, v in dl.items() if v["empty"]},
        "short": {k: v["short"] for k, v in dl.items() if v["short"]},
        "imported": res,
        "last": last,
        "secs": round(time.time() - t0, 1),
    }
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.path.insert(0, os.path.dirname(__file__))
    raise SystemExit(main())
