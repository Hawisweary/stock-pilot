#!/usr/bin/env python3
"""阶段 3 提前下载(P1 第 1–3 条):Tushare A 股原始数据 → parquet 暂存,不写数据库。

ArcticDB(阶段 2 / D7)建好之前先把原始数据落盘,之后由导入脚本写进 ArcticDB。
每个交易日一个文件,已存在就跳过(可随时中断、重跑续传);先写 .tmp 再改名,不会留下半个文件。

  cd backend && ../venv-quant/bin/python scripts/stage3_download.py                  # 2015-01-01 至最新完整交易日
  cd backend && ../venv-quant/bin/python scripts/stage3_download.py --start 20150105 --end 20150109
  cd backend && ../venv-quant/bin/python scripts/stage3_download.py --check          # 只读:盘点已下载 / 缺失

数据集(第一批):
  trade_cal.parquet                       上交所交易日历
  stock_basic_{L,D,P}.parquet             上市 / 退市 / 暂停上市 股票列表(退市股用于避免幸存者偏差)
  daily/YYYYMMDD.parquet                  日线(未复权)
  adj_factor/YYYYMMDD.parquet             复权因子
  daily_basic/YYYYMMDD.parquet            每日指标(换手、市值、PE/PB 等)

主机上运行时避让调度任务:有调度子进程(run_scheduled_job)在跑,或临近开盘 / 每日 / 夜间 / 技术面重试
任务的开始时刻,就暂停,不和它们抢 Tushare 每分钟额度。原始数据只在本地使用,不外发(Tushare 条款)。
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config  # noqa: E402

CN = ZoneInfo("Asia/Shanghai")
DEFAULT_OUT = Path(config.DATA_DIR) / "staging" / "tushare"
DAILY_SETS = ("daily", "adj_factor", "daily_basic")
STOCK_BASIC_FIELDS = "ts_code,symbol,name,area,industry,market,exchange,list_status,list_date,delist_date,is_hs"

# 北京时间暂停窗口(开始, 结束),对应调度:夜间 02:00、技术面重试 08:00、开盘 09:35、每日 15:30
PAUSE_WINDOWS = [((1, 50), (3, 15)), ((7, 50), (8, 30)), ((9, 25), (9, 55)), ((15, 20), (17, 45))]


def log(msg: str) -> None:
    print(f"{datetime.now(CN):%m-%d %H:%M:%S} {msg}", flush=True)


# ── 避让调度 ─────────────────────────────────────────────────────────


def _scheduler_busy() -> bool:
    try:
        out = subprocess.run(["pgrep", "-f", "run_scheduled_job"], capture_output=True, text=True, timeout=10)
        return bool(out.stdout.strip())
    except Exception:  # noqa: BLE001 —— 查不了就不拦
        return False


def _in_pause_window(now: datetime) -> bool:
    m = now.hour * 60 + now.minute
    return any(h0 * 60 + m0 <= m < h1 * 60 + m1 for (h0, m0), (h1, m1) in PAUSE_WINDOWS)


def wait_if_needed(respect: bool) -> None:
    if not respect:
        return
    announced = False
    while True:
        now = datetime.now(CN)
        busy = _scheduler_busy()
        if not busy and not _in_pause_window(now):
            if announced:
                log("· 恢复下载")
            return
        if not announced:
            log(f"· 暂停:{'调度子进程在跑' if busy else '临近调度任务'}(北京 {now:%H:%M}),每分钟检查一次")
            announced = True
        time.sleep(60)


# ── Tushare 调用 ─────────────────────────────────────────────────────


def call(fn, respect: bool, **kw):
    from services.tushare_adapter import _is_rate_limit_error, _throttle

    for attempt in range(4):
        wait_if_needed(respect)
        _throttle()
        try:
            return fn(**kw)
        except Exception as e:  # noqa: BLE001
            if attempt == 3:
                raise
            pause = 65 if _is_rate_limit_error(e) else 5 * (attempt + 1)
            log(f"· {getattr(fn, '__name__', 'call')} {kw} 失败({str(e)[:80]}),{pause}s 后重试")
            time.sleep(pause)
    return None


def write_parquet(df, path: Path) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".parquet.tmp")
    df.to_parquet(tmp, index=False)
    os.replace(tmp, path)
    return len(df)


# ── 下载 ─────────────────────────────────────────────────────────────


def download_static(pro, out: Path, end: str, respect: bool) -> dict:
    res = {}
    cal = call(pro.trade_cal, respect, exchange="SSE", start_date="20150101", end_date=end)
    res["trade_cal"] = write_parquet(cal, out / "trade_cal.parquet")
    for st in ("L", "D", "P"):
        df = call(pro.stock_basic, respect, list_status=st, fields=STOCK_BASIC_FIELDS)
        res[f"stock_basic_{st}"] = write_parquet(df, out / f"stock_basic_{st}.parquet")
    return res


def trading_days(out: Path, start: str, end: str) -> list[str]:
    import pandas as pd

    cal = pd.read_parquet(out / "trade_cal.parquet")
    days = cal.loc[cal["is_open"].astype(int) == 1, "cal_date"].astype(str)
    return sorted(d for d in days if start <= d <= end)


def download_daily(pro, out: Path, days: list[str], respect: bool) -> dict:
    fns = {"daily": pro.daily, "adj_factor": pro.adj_factor, "daily_basic": pro.daily_basic}
    stats = {k: {"written": 0, "skipped": 0, "empty": [], "rows": 0} for k in DAILY_SETS}
    t0 = time.time()
    for i, d in enumerate(days, 1):
        for name in DAILY_SETS:
            path = out / name / f"{d}.parquet"
            if path.exists():
                stats[name]["skipped"] += 1
                continue
            df = call(fns[name], respect, trade_date=d)
            if df is None or df.empty:  # 还没发布或接口异常:不落空文件,下次重跑再取
                stats[name]["empty"].append(d)
                continue
            stats[name]["rows"] += write_parquet(df, path)
            stats[name]["written"] += 1
        if i % 50 == 0 or i == len(days):
            done = {k: v["written"] + v["skipped"] for k, v in stats.items()}
            log(f"[{i}/{len(days)}] {d} 已有 {done} · 本次新写 {sum(v['written'] for v in stats.values())} 个文件 · {time.time() - t0:.0f}s")
    return stats


# ── 盘点(只读) ───────────────────────────────────────────────────────


def check(out: Path, start: str, end: str) -> int:
    import pandas as pd

    if not (out / "trade_cal.parquet").exists():
        print(f"{out} 下还没有 trade_cal.parquet")
        return 1
    days = trading_days(out, start, end)
    print(f"目录 {out} · 交易日 {len(days)} 天({days[0] if days else '-'} ~ {days[-1] if days else '-'})")
    for st in ("L", "D", "P"):
        p = out / f"stock_basic_{st}.parquet"
        print(f"stock_basic_{st}: {len(pd.read_parquet(p)) if p.exists() else '缺'} 行")
    size = 0
    for name in DAILY_SETS:
        have = {p.stem for p in (out / name).glob("*.parquet")} if (out / name).exists() else set()
        miss = [d for d in days if d not in have]
        size += sum(p.stat().st_size for p in (out / name).glob("*.parquet")) if have else 0
        print(f"{name}: {len(have & set(days))}/{len(days)} 天,缺 {len(miss)}" + (f"(如 {miss[:3]})" if miss else ""))
    print(f"占用 {size / 1e6:.0f} MB")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="20150101")
    ap.add_argument("--end", help="默认最新完整交易日(config.latest_trading_date)")
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    ap.add_argument("--check", action="store_true", help="只读盘点,不调接口")
    ap.add_argument("--no-respect-schedule", action="store_true", help="开发机测试用:不避让调度任务")
    args = ap.parse_args()

    out = Path(args.out)
    end = args.end or config.latest_trading_date().replace("-", "")
    if args.check:
        return check(out, args.start, end)

    from services.tushare_adapter import _pro

    respect = not args.no_respect_schedule
    pro = _pro()
    t0 = time.time()
    log(f"开始:{args.start} ~ {end} → {out}(避让调度:{'是' if respect else '否'})")
    static = download_static(pro, out, end, respect)
    log(f"静态表 {static}")
    days = trading_days(out, args.start, end)
    stats = download_daily(pro, out, days, respect)
    summary = {
        "range": [args.start, end], "trading_days": len(days), "static": static,
        "daily_sets": {k: {**v, "empty": v["empty"][:20], "n_empty": len(v["empty"])} for k, v in stats.items()},
        "secs": round(time.time() - t0), "finished_at": datetime.now(CN).isoformat(timespec="seconds"),
    }
    (out / "manifest.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    log(f"完成 · {json.dumps({k: {x: v[x] for x in ('written', 'skipped', 'n_empty', 'rows')} for k, v in summary['daily_sets'].items()}, ensure_ascii=False)} · {summary['secs']}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
