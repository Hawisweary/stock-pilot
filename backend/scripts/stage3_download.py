#!/usr/bin/env python3
"""阶段 3 提前下载(P1 第 1–3 条):Tushare A 股原始数据 → parquet 暂存,不写数据库。

ArcticDB(阶段 2 / D7)建好之前先把原始数据落盘,之后由导入脚本写进 ArcticDB。
每个交易日一个文件,已存在就跳过(可随时中断、重跑续传);先写 .tmp 再改名,不会留下半个文件。

  cd backend && ../venv-quant/bin/python scripts/stage3_download.py                  # 2015-01-01 至最新完整交易日
  cd backend && ../venv-quant/bin/python scripts/stage3_download.py --start 20150105 --end 20150109
  cd backend && ../venv-quant/bin/python scripts/stage3_download.py --check          # 只读:盘点已下载 / 缺失
  cd backend && ../venv-quant/bin/python scripts/stage3_download.py --sets fin,sw,index_weight,namechange   # 第二批

数据集(第一批):
  trade_cal.parquet                       上交所交易日历
  stock_basic_{L,D,P}.parquet             上市 / 退市 / 暂停上市 股票列表(退市股用于避免幸存者偏差)
  daily/YYYYMMDD.parquet                  日线(未复权)
  adj_factor/YYYYMMDD.parquet             复权因子
  daily_basic/YYYYMMDD.parquet            每日指标(换手、市值、PE/PB 等)

第二批(--sets fin,sw,index_weight,namechange):
  fin/{income,balancesheet,cashflow,fina_indicator}/YYYYMMDD.parquet
                                          三大报表 + 财务指标,按报告期整市场拉,全字段(P1 第 5 条);
                                          含 ann_date / f_ann_date / update_flag,按公告日对齐时用
  sw/classify_SW2014.parquet、classify_SW2021.parquet   申万行业分类(L1–L3)
  sw/member_Y.parquet、member_N.parquet   申万行业成分:当前 / 已调出(带 in_date / out_date,P9)
  index_weight/{指数}/YYYYMM.parquet      沪深 300、中证 500、中证 800、中证 1000 月度成分和权重(P10)
  namechange/YYYY.parquet                 历史名称变更(含 ST / *ST,P5)

业绩预告 / 快报(--sets alerts):
  alerts/{forecast,express}/YYYYMMDD.parquet   按报告期整市场拉;ann_date 是这次公告日,first_ann_date 是首次公告日

指数日线(--sets index_daily,D25 市场状态研究用;每次整段重拉,文件很小):
  index_daily/{指数}.parquet              宽基指数,2005 年起
  sw_daily/{行业指数}.parquet             申万 2021 版一级行业指数,接口有多早取多早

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
ALL_SETS = ("base", "fin", "sw", "index_weight", "namechange", "alerts", "index_daily")
INDEXES = ("000300.SH", "000905.SH", "000906.SH", "000852.SH")  # 沪深 300、中证 500、中证 800、中证 1000
BROAD = ("000001.SH", "399001.SZ", "000016.SH", "000300.SH", "000905.SH", "000906.SH", "000852.SH", "399006.SZ")  # 上证、深成、上证 50、沪深 300、中证 500 / 800 / 1000、创业板

# 默认不返回的字段(Tushare 文档"默认显示 = N",2026-12-02 核对);请求时与默认列合并成全字段
FIN_EXTRA = {
    "income": "net_after_nr_lp_correct,credit_impa_loss,net_expo_hedging_benefits,oth_impair_loss_assets,"
              "total_opcost,amodcost_fin_assets,oth_income,asset_disp_income,continued_net_profit,end_net_profit",
    "balancesheet": "oth_eq_invest,oth_illiq_fin_assets,oth_eq_ppbond,receiv_financing,use_right_assets,lease_liab",
    "cashflow": "",
    "fina_indicator": "invturn_days,arturn_days,inv_turn,valuechange_income,interst_income,daa,roe_avg,opincome_of_ebt,"
                      "investincome_of_ebt,n_op_profit_of_ebt,tax_to_ebt,dtprofit_to_profit,salescash_to_or,ocf_to_or,"
                      "ocf_to_opincome,capitalized_to_da,ocf_to_interestdebt,ocf_to_netdebt,ebit_to_interest,"
                      "longdebt_to_workingcapital,ebitda_to_debt,profit_prefin_exp,non_op_profit,op_to_ebt,nop_to_ebt,"
                      "ocf_to_profit,cash_to_liqdebt,cash_to_liqdebt_withinterest,op_to_liqdebt,op_to_debt,roic_yearly,"
                      "total_fa_trun,q_opincome,q_investincome,q_dtprofit,q_eps,q_netprofit_margin,q_gsprofit_margin,"
                      "q_exp_to_sales,q_profit_to_gr,q_adminexp_to_gr,q_finaexp_to_gr,q_impair_to_gr_ttm,q_op_to_gr,"
                      "q_opincome_to_ebt,q_investincome_to_ebt,q_dtprofit_to_profit,q_salescash_to_or,q_ocf_to_or,"
                      "q_gr_yoy,q_gr_qoq,q_sales_qoq,q_op_yoy,q_profit_yoy,q_profit_qoq,q_netprofit_yoy,"
                      "q_netprofit_qoq,rd_exp,update_flag",
}
STOCK_BASIC_FIELDS = "ts_code,symbol,name,area,industry,market,exchange,list_status,list_date,delist_date,is_hs"

# 北京时间暂停窗口(开始, 结束),对应调度:夜间 02:00、技术面重试 08:00、开盘 09:35、每日 15:30
PAUSE_WINDOWS = [((1, 50), (3, 15)), ((7, 50), (8, 30)), ((9, 25), (9, 55)), ((15, 20), (17, 45))]


def log(msg: str) -> None:
    print(f"{datetime.now(CN):%m-%d %H:%M:%S} {msg}", flush=True)


# ── 避让调度 ─────────────────────────────────────────────────────────


def _scheduler_busy() -> bool:
    try:
        # 只认脚本文件名,避免匹配到命令里含 "run_scheduled_job" 字样的 shell
        out = subprocess.run(["pgrep", "-f", r"run_scheduled_job\.py"], capture_output=True, text=True, timeout=10)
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


def fetch_all(fn, respect: bool, stop_below: int | None = None, **kw):
    """按 offset 翻页直到取空(各接口单次上限不同,如 balancesheet_vip 7000 行)。

    stop_below:已知单次上限远大于一页可能的行数时(如指数月度成分最多 1000 行),
    返回行数少于它就不再多调一次确认取空,省一半调用。
    """
    import warnings

    import pandas as pd

    frames, offset = [], 0
    while True:
        df = call(fn, respect, offset=offset, **kw) if offset else call(fn, respect, **kw)
        if df is None or df.empty:
            break
        frames.append(df)
        offset += len(df)
        if stop_below and len(df) < stop_below:
            break
    if not frames:
        return pd.DataFrame()
    with warnings.catch_warnings():  # 拼接含全空列的分页时 pandas 的 FutureWarning,不影响结果
        warnings.simplefilter("ignore", FutureWarning)
        return pd.concat(frames, ignore_index=True).drop_duplicates()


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


def _prev_rows(out: Path, name: str, day: str) -> int | None:
    """同一数据集里 day 之前最近一个文件的行数;没有返回 None。"""
    import pyarrow.parquet as pq

    prev = sorted(f for f in (out / name).glob("*.parquet") if f.stem < day)
    return pq.ParquetFile(prev[-1]).metadata.num_rows if prev else None


def download_daily(pro, out: Path, days: list[str], respect: bool, min_ratio: float | None = None) -> dict:
    """min_ratio:行数不到前一个交易日文件的这个比例就不落文件(当天数据可能还没发全),下次重跑再取。
    文件一旦写下就会被跳过,所以每日同步(arctic_daily_sync)必须开;历史补下默认不开。"""
    fns = {"daily": pro.daily, "adj_factor": pro.adj_factor, "daily_basic": pro.daily_basic}
    stats = {k: {"written": 0, "skipped": 0, "empty": [], "short": [], "rows": 0} for k in DAILY_SETS}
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
            if min_ratio:
                prev = _prev_rows(out, name, d)
                if prev and len(df) < prev * min_ratio:
                    stats[name]["short"].append(f"{d}:{len(df)}/{prev}")
                    continue
            stats[name]["rows"] += write_parquet(df, path)
            stats[name]["written"] += 1
        if i % 50 == 0 or i == len(days):
            done = {k: v["written"] + v["skipped"] for k, v in stats.items()}
            log(f"[{i}/{len(days)}] {d} 已有 {done} · 本次新写 {sum(v['written'] for v in stats.values())} 个文件 · {time.time() - t0:.0f}s")
    return stats


# ── 第二批 ───────────────────────────────────────────────────────────


def quarter_ends(start: str, end: str) -> list[str]:
    out = []
    for y in range(int(start[:4]), int(end[:4]) + 1):
        for md in ("0331", "0630", "0930", "1231"):
            d = f"{y}{md}"
            if start <= d <= end:
                out.append(d)
    return out


def download_fin(pro, out: Path, end: str, respect: bool) -> dict:
    """三大报表 + 财务指标,2014 年报起(2015 年研究要用上一年年报)。"""
    periods = quarter_ends("20141231", end)
    stats = {}
    for name, extra in FIN_EXTRA.items():
        fn = getattr(pro, f"{name}_vip")
        probe = call(fn, respect, period="20231231")  # 取默认列,与 N 字段合并成全字段
        fields = ",".join(list(probe.columns) + [e for e in extra.split(",") if e and e not in probe.columns])
        st = {"written": 0, "skipped": 0, "empty": [], "rows": 0, "n_fields": len(fields.split(","))}
        for p in periods:
            path = out / "fin" / name / f"{p}.parquet"
            if path.exists():
                st["skipped"] += 1
                continue
            df = fetch_all(fn, respect, period=p, fields=fields)
            if df.empty:
                st["empty"].append(p)
                continue
            st["rows"] += write_parquet(df, path)
            st["written"] += 1
        log(f"[报表] {name}:{st['n_fields']} 列,新写 {st['written']} 期 / 跳过 {st['skipped']} / 空 {st['empty']}")
        stats[name] = st
    return stats


def download_alerts(pro, out: Path, end: str, respect: bool) -> dict:
    """业绩预告、业绩快报,2014 年报起。最近 3 个报告期还会有新公告,每次重拉。"""
    periods, stats = quarter_ends("20141231", end), {}
    nxt = [q for q in quarter_ends(end, f"{int(end[:4]) + 1}1231") if q > end][:1]                      # 预告会早于报告期末,多取一期
    for name in ("forecast", "express"):
        st = {"written": 0, "skipped": 0, "empty": [], "rows": 0}
        for p in dict.fromkeys(periods + nxt):
            path = out / "alerts" / name / f"{p}.parquet"
            if path.exists() and p not in periods[-3:] + nxt:
                st["skipped"] += 1
                continue
            df = fetch_all(getattr(pro, f"{name}_vip"), respect, period=p)
            if df.empty:
                st["empty"].append(p)
                continue
            st["rows"] += write_parquet(df, path)
            st["written"] += 1
        log(f"[业绩预告 / 快报] {name}:新写 {st['written']} 期 {st['rows']} 行 / 跳过 {st['skipped']} / 空 {st['empty']}")
        stats[name] = st
    return stats


def download_sw(pro, out: Path, respect: bool) -> dict:
    import pandas as pd

    res = {}
    for src in ("SW2014", "SW2021"):
        df = pd.concat([call(pro.index_classify, respect, level=lv, src=src) for lv in ("L1", "L2", "L3")],
                       ignore_index=True)
        res[f"classify_{src}"] = write_parquet(df, out / "sw" / f"classify_{src}.parquet")
    for flag in ("Y", "N"):
        res[f"member_{flag}"] = write_parquet(fetch_all(pro.index_member_all, respect, is_new=flag),
                                              out / "sw" / f"member_{flag}.parquet")
    log(f"[申万] {res}")
    return res


def download_index_weight(pro, out: Path, end: str, respect: bool) -> dict:
    import calendar

    months = [f"{y}{m:02d}" for y in range(2015, int(end[:4]) + 1) for m in range(1, 13) if f"{y}{m:02d}" <= end[:6]]
    stats = {}
    for code in INDEXES:
        st = {"written": 0, "skipped": 0, "empty": []}
        for ym in months:
            path = out / "index_weight" / code / f"{ym}.parquet"
            if path.exists():
                st["skipped"] += 1
                continue
            last = calendar.monthrange(int(ym[:4]), int(ym[4:]))[1]
            df = fetch_all(pro.index_weight, respect, stop_below=2000,
                           index_code=code, start_date=f"{ym}01", end_date=f"{ym}{last:02d}")
            if df.empty:  # 当月还没发布等:不落文件
                st["empty"].append(ym)
                continue
            write_parquet(df, path)
            st["written"] += 1
        log(f"[指数成分] {code}:新写 {st['written']} 月 / 跳过 {st['skipped']} / 空 {st['empty'][-3:]}")
        stats[code] = st
    return stats


def download_index_daily(pro, out: Path, end: str, respect: bool) -> dict:
    """宽基指数和申万一级行业指数日线,整段取;行数比已有文件少就不覆盖。"""
    import pandas as pd

    sw = pd.read_parquet(out / "sw" / "classify_SW2021.parquet")
    jobs = [("index_daily", pro.index_daily, c) for c in BROAD] + [("sw_daily", pro.sw_daily, c) for c in sw.loc[sw["level"] == "L1", "index_code"]]
    stats = {"index_daily": {}, "sw_daily": {}}
    for name, fn, code in jobs:
        df = fetch_all(fn, respect, ts_code=code, start_date="20050101", end_date=end)
        path = out / name / f"{code}.parquet"
        if df.empty or (path.exists() and len(df) < len(pd.read_parquet(path, columns=["trade_date"]))):
            stats[name][code] = "空或变少,没写"
            continue
        df = df.drop_duplicates("trade_date").sort_values("trade_date")
        write_parquet(df, path)
        stats[name][code] = [len(df), str(df["trade_date"].iloc[0]), str(df["trade_date"].iloc[-1])]
    log(f"[指数日线] {stats}")
    return stats


def download_namechange(pro, out: Path, end: str, respect: bool) -> dict:
    res = {}
    for y in range(2015, int(end[:4]) + 1):
        path = out / "namechange" / f"{y}.parquet"
        if path.exists() and str(y) != end[:4]:  # 当年的会继续增加,每次重拉
            continue
        df = fetch_all(pro.namechange, respect, start_date=f"{y}0101", end_date=min(end, f"{y}1231"))
        res[y] = write_parquet(df, path) if not df.empty else 0
    log(f"[名称变更] {res}")
    return res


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
    for name in FIN_EXTRA:
        d = out / "fin" / name
        if d.exists():
            have = sorted(p.stem for p in d.glob("*.parquet"))
            miss = [p for p in quarter_ends("20141231", end) if p not in have]
            print(f"fin/{name}: {len(have)} 期({have[0] if have else '-'} ~ {have[-1] if have else '-'}),缺 {len(miss)}"
                  + (f"(如 {miss[-3:]})" if miss else ""))
    for f in sorted((out / "sw").glob("*.parquet")) if (out / "sw").exists() else []:
        print(f"sw/{f.name}: {len(pd.read_parquet(f))} 行")
    for code in INDEXES:
        d = out / "index_weight" / code
        if d.exists():
            have = sorted(p.stem for p in d.glob("*.parquet"))
            print(f"index_weight/{code}: {len(have)} 月({have[0]} ~ {have[-1]})")
    if (out / "namechange").exists():
        print(f"namechange: {sorted(p.stem for p in (out / 'namechange').glob('*.parquet'))}")
    total = sum(p.stat().st_size for p in out.rglob("*.parquet"))
    print(f"占用 {size / 1e6:.0f} MB(日线类)· 全部 {total / 1e6:.0f} MB")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="20150101")
    ap.add_argument("--end", help="默认最新完整交易日(config.latest_trading_date)")
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    ap.add_argument("--check", action="store_true", help="只读盘点,不调接口")
    ap.add_argument("--no-respect-schedule", action="store_true", help="开发机测试用:不避让调度任务")
    ap.add_argument("--sets", default="base", help=f"逗号分隔:{','.join(ALL_SETS)}(默认 base = 第一批)")
    args = ap.parse_args()

    out = Path(args.out)
    end = args.end or config.latest_trading_date().replace("-", "")
    if args.check:
        return check(out, args.start, end)

    from services.tushare_adapter import _pro

    sets = [x.strip() for x in args.sets.split(",") if x.strip()]
    bad = [x for x in sets if x not in ALL_SETS]
    if bad:
        print(f"未知数据集 {bad},可选 {ALL_SETS}")
        return 2
    respect = not args.no_respect_schedule
    pro = _pro()
    t0 = time.time()
    log(f"开始:{args.start} ~ {end} · {sets} → {out}(避让调度:{'是' if respect else '否'})")
    summary: dict = {"range": [args.start, end], "sets": sets}
    if "base" in sets:
        summary["static"] = download_static(pro, out, end, respect)
        log(f"静态表 {summary['static']}")
        days = trading_days(out, args.start, end)
        stats = download_daily(pro, out, days, respect)
        summary["trading_days"] = len(days)
        summary["daily_sets"] = {k: {**v, "empty": v["empty"][:20], "n_empty": len(v["empty"])} for k, v in stats.items()}
    if "fin" in sets:
        st = download_fin(pro, out, end, respect)
        summary["fin"] = {k: {**v, "n_empty": len(v["empty"])} for k, v in st.items()}
    if "index_daily" in sets:
        summary["index_daily"] = download_index_daily(pro, out, end, respect)
    if "sw" in sets:
        summary["sw"] = download_sw(pro, out, respect)
    if "index_weight" in sets:
        summary["index_weight"] = download_index_weight(pro, out, end, respect)
    if "alerts" in sets:
        summary["alerts"] = download_alerts(pro, out, end, respect)
    if "namechange" in sets:
        summary["namechange"] = download_namechange(pro, out, end, respect)
    summary["secs"] = round(time.time() - t0)
    summary["finished_at"] = datetime.now(CN).isoformat(timespec="seconds")
    name = "manifest.json" if sets == ["base"] else f"manifest_{'_'.join(sets)}.json"
    (out / name).write_text(json.dumps(summary, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    brief = {k: {x: v[x] for x in ("written", "skipped", "n_empty", "rows")} for k, v in summary.get("daily_sets", {}).items()}
    brief.update({f"fin.{k}": {x: v[x] for x in ("written", "skipped", "n_empty")} for k, v in summary.get("fin", {}).items()})
    log(f"完成 · {json.dumps(brief, ensure_ascii=False)} · {summary['secs']}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
