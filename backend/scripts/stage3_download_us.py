#!/usr/bin/env python3
"""阶段 3 提前下载 · 美股(P3):标普 500 历史成分 + 2016 年以来成分股日线(含退市股)→ 暂存,不写数据库。

  cd backend && ../venv-quant/bin/python scripts/stage3_download_us.py --sets sp500        # 历史成分 + 与 Wikipedia 对账
  cd backend && ../venv-quant/bin/python scripts/stage3_download_us.py --sets us_prices    # yfinance 日线(在市 + 调出但仍交易的)
  cd backend && ../venv-quant/bin/python scripts/stage3_download_us.py --sets us_tiingo    # yfinance 拿不到的退市股,Tiingo 补
  cd backend && ../venv-quant/bin/python scripts/stage3_download_us.py --sets us_extra     # 调出后才改代码的新代码(yfinance)
  cd backend && ../venv-quant/bin/python scripts/stage3_download_us.py --sets us_tiingo_fix  # 按导入结果,缺数据的再用 Tiingo 补
  cd backend && ../venv-quant/bin/python scripts/stage3_download_us.py --check             # 只读盘点

输出 data/staging/us/:
  sp500/components.csv                 fja05680/sp500(MIT)固定版本:1996 年起每日成分
  sp500/ticker_start_end.csv           同仓库:每个代码进出标普 500 的起止日
  sp500/wiki_current.parquet           Wikipedia 当前成分表(含 CIK、GICS)
  sp500/wiki_changes.parquet           Wikipedia 成分变动表
  sp500/members_2016.parquet           2016-01-01 以来任一天在成分里的代码及区间(合并 Wikipedia 补的新变动)
  sp500/reconcile.json                 固定版本最后一天与 Wikipedia 当前成分的差异(需按标普公告核对)
  prices_yf/{TICKER}.parquet           yfinance 日线(未复权 OHLC + Adj Close + Volume),2015-01-01 起
  prices_tiingo/{TICKER}.parquet       Tiingo 日线(含复权列)
  tiingo_plan.json                     哪些代码走 Tiingo、哪些因代码复用 / 无记录跳过

Tiingo 免费档每小时 50 次,应用本身也在用,这里默认每小时最多 30 次;每个代码 1 次请求。
代码复用:Tiingo 的代码表(supported_tickers.zip,不占额度)给出每个代码的起止日期,
与成分区间不重叠的视为被别的公司复用,跳过不请求;下载后再核对数据末日接近调出日。
原始数据只在本机使用,不外发。
"""
from __future__ import annotations

import argparse
import io
import json
import os
import subprocess
import sys
import time
import zipfile
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config  # noqa: E402

OUT = Path(config.DATA_DIR) / "staging" / "us"
SP500_REPO = "fja05680/sp500"
SP500_SHA = "a2430f2af0c79ddf0748e91de11bdeb1616ab5a7"  # 2026-09-07 更新;换版本时改这里并重新对账
SP500_FILES = {
    "components.csv": "S%26P%20500%20Historical%20Components%20%26%20Changes%20(Updated).csv",
    "ticker_start_end.csv": "sp500_ticker_start_end.csv",
}
WIKI_URL = "https://en.wikipedia.org/wiki/List_of_S%26P_500_companies"
TIINGO_TICKERS_ZIP = "https://apimedia.tiingo.com/docs/tiingo/daily/supported_tickers.zip"
UA = "stock-pilot-research/1.0 (personal research)"
SINCE = "2016-01-01"
PRICE_START = "2015-01-01"


def log(msg: str) -> None:
    print(f"{datetime.now():%m-%d %H:%M:%S} {msg}", flush=True)


def yf_symbol(t: str) -> str:
    return t.replace(".", "-").upper()


def write_parquet(df, path: Path) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".parquet.tmp")
    df.to_parquet(tmp, index=False)
    os.replace(tmp, path)
    return len(df)


def _scheduler_busy() -> bool:
    try:
        # 只认脚本文件名,避免匹配到命令里含 "run_scheduled_job" 字样的 shell
        out = subprocess.run(["pgrep", "-f", r"run_scheduled_job\.py"], capture_output=True, text=True, timeout=10)
        return bool(out.stdout.strip())
    except Exception:  # noqa: BLE001
        return False


def wait_scheduler(respect: bool) -> None:
    """美股每日任务(用 yfinance / Tiingo)在跑时暂停。"""
    if not respect:
        return
    announced = False
    while _scheduler_busy():
        if not announced:
            log("· 暂停:调度子进程在跑,每分钟检查一次")
            announced = True
        time.sleep(60)
    if announced:
        log("· 恢复下载")


# ── 标普 500 历史成分 ────────────────────────────────────────────────


def build_members(components, wiki_changes=None, since: str = SINCE):
    """每日成分表 → 每个代码的连续在册区间(只保留 since 以后有交集的)。

    components:列 date、tickers(逗号分隔)。区间按相邻两行之间是否仍在册切分,
    end 为最后一个在册日;仍在最后一行里的 end 记为 None(至今)。
    """
    import pandas as pd

    comp = components.copy()
    comp["date"] = pd.to_datetime(comp["date"]).dt.strftime("%Y-%m-%d")
    comp = comp.sort_values("date")
    dates = comp["date"].tolist()
    sets = [set(t.strip() for t in str(x).split(",") if t.strip()) for x in comp["tickers"]]
    rows, open_since = [], {}
    prev: set = set()
    for d, cur in zip(dates, sets):
        for t in cur - prev:
            open_since[t] = d
        for t in prev - cur:
            rows.append((t, open_since.pop(t), last_date))
        prev, last_date = cur, d
    for t, s in open_since.items():
        rows.append((t, s, None))
    m = pd.DataFrame(rows, columns=["ticker", "start", "end"])
    m = m[m["end"].isna() | (m["end"] >= since)].sort_values(["ticker", "start"]).reset_index(drop=True)
    m["source"] = "fja05680"
    return m


def reconcile(members, wiki_current, last_date: str) -> dict:
    cur_fja = set(members.loc[members["end"].isna(), "ticker"])
    cur_wiki = set(wiki_current["Symbol"].astype(str).str.strip())
    return {
        "fja_last_date": last_date,
        "in_wiki_not_fja": sorted(cur_wiki - cur_fja),
        "in_fja_not_wiki": sorted(cur_fja - cur_wiki),
        "note": "差异是固定版本之后的成分变动,按标普公告核对日期后补进 members(导入阶段处理)",
    }


def download_sp500(out: Path) -> dict:
    import pandas as pd
    import requests

    d = out / "sp500"
    d.mkdir(parents=True, exist_ok=True)
    for name, remote in SP500_FILES.items():
        url = f"https://raw.githubusercontent.com/{SP500_REPO}/{SP500_SHA}/{remote}"
        r = requests.get(url, timeout=60, headers={"User-Agent": UA})
        r.raise_for_status()
        (d / name).write_bytes(r.content)
    r = requests.get(WIKI_URL, timeout=60, headers={"User-Agent": UA})
    r.raise_for_status()
    tables = pd.read_html(io.StringIO(r.text))
    cur = next(t for t in tables if "Symbol" in t.columns and "CIK" in t.columns)
    chg = next((t for t in tables if t is not cur and len(t) > 50), None)
    write_parquet(cur.astype(str), d / "wiki_current.parquet")
    if chg is not None:
        chg.columns = [" ".join(str(x) for x in c).strip() if isinstance(c, tuple) else str(c) for c in chg.columns]
        write_parquet(chg.astype(str), d / "wiki_changes.parquet")
    comp = pd.read_csv(d / "components.csv")
    members = build_members(comp)
    last = pd.to_datetime(comp["date"]).max().strftime("%Y-%m-%d")
    rec = reconcile(members, cur, last)
    # Wikipedia 有、固定版本没有的:先按"最后一天之后加入、至今在册"补一条,标 source=wikipedia,导入前核对日期
    import pandas as pd  # noqa: F811

    add = pd.DataFrame({"ticker": rec["in_wiki_not_fja"], "start": last, "end": None, "source": "wikipedia"})
    members.loc[members["ticker"].isin(rec["in_fja_not_wiki"]) & members["end"].isna(), "end"] = last
    members = pd.concat([members, add], ignore_index=True)
    write_parquet(members, d / "members_2016.parquet")
    (d / "reconcile.json").write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
    res = {"components_rows": len(comp), "last_date": last, "members_2016": len(members),
           "tickers_2016": members["ticker"].nunique(), "wiki_current": len(cur),
           "in_wiki_not_fja": len(rec["in_wiki_not_fja"]), "in_fja_not_wiki": len(rec["in_fja_not_wiki"])}
    log(f"[标普 500] {res}")
    return res


# ── yfinance 日线 ────────────────────────────────────────────────────


def load_members(out: Path):
    import pandas as pd

    return pd.read_parquet(out / "sp500" / "members_2016.parquet")


def download_yf(out: Path, respect: bool, batch: int = 40, limit: int | None = None) -> dict:
    import warnings

    import pandas as pd
    import yfinance as yf

    warnings.filterwarnings("ignore")
    members = load_members(out)
    tickers = sorted({yf_symbol(t) for t in members["ticker"]})
    d = out / "prices_yf"
    todo = [t for t in tickers if not (d / f"{t}.parquet").exists()][:limit]
    log(f"[yfinance] 代码 {len(tickers)} 个,已有 {len(tickers) - len(todo)},待下载 {len(todo)}")
    got, missing = 0, []
    for i in range(0, len(todo), batch):
        wait_scheduler(respect)
        chunk = todo[i:i + batch]
        df = yf.download(chunk, start=PRICE_START, progress=False, auto_adjust=False, actions=True,
                         threads=True, group_by="ticker")
        for t in chunk:
            try:
                sub = df[t] if getattr(df.columns, "nlevels", 1) > 1 else df
            except (KeyError, TypeError):
                sub = None
            if sub is None or sub.dropna(how="all").empty:
                missing.append(t)
                continue
            sub = sub.dropna(how="all").reset_index().rename(columns=str)
            sub.insert(0, "ticker", t)
            write_parquet(sub, d / f"{t}.parquet")
            got += 1
        log(f"[yfinance] {min(i + batch, len(todo))}/{len(todo)} · 新写 {got} · 无数据 {len(missing)}")
        time.sleep(2)
    # 批量下载偶尔整批漏掉在市股票(限流 / 超时),无数据的逐只再试一次
    if missing:
        retry, missing = missing, []
        for t in retry:
            wait_scheduler(respect)
            sub = yf.download(t, start=PRICE_START, progress=False, auto_adjust=False, actions=True)
            if sub is None or sub.dropna(how="all").empty:
                missing.append(t)
                continue
            if getattr(sub.columns, "nlevels", 1) > 1:
                sub.columns = sub.columns.get_level_values(0)
            sub = sub.dropna(how="all").reset_index().rename(columns=str)
            sub.insert(0, "ticker", t)
            write_parquet(sub, d / f"{t}.parquet")
            got += 1
            time.sleep(0.5)
        log(f"[yfinance] 逐只重试 {len(retry)} 个 · 补到 {len(retry) - len(missing)} · 仍无数据 {len(missing)}")
    (d.parent / "yf_missing.json").write_text(json.dumps(sorted(set(missing)), indent=0), encoding="utf-8")
    return {"tickers": len(tickers), "written": got, "missing": len(missing)}


def download_extra(out: Path, respect: bool) -> dict:
    """调出标普后才改代码的公司(如 GPS → GAP):新代码不在成分里,上面没下载。名单见 services/us_universe.RENAMES。"""
    import warnings

    import pandas as pd
    import yfinance as yf

    from services import us_universe as uu

    warnings.filterwarnings("ignore")
    u = uu.build_universe(pd.read_csv(out / "sp500" / "components.csv"))
    d = out / "prices_yf"
    want = [yf_symbol(t) for t in uu.rename_successors_outside(u)]
    todo = [t for t in want if not (d / f"{t}.parquet").exists()]
    log(f"[改名新代码] {len(want)} 个:{want};待下载 {todo}")
    got, missing = [], []
    for t in todo:
        wait_scheduler(respect)
        sub = yf.download(t, start=PRICE_START, progress=False, auto_adjust=False, actions=True)
        if sub is None or sub.dropna(how="all").empty:
            missing.append(t)
            continue
        if getattr(sub.columns, "nlevels", 1) > 1:
            sub.columns = sub.columns.get_level_values(0)
        sub = sub.dropna(how="all").reset_index().rename(columns=str)
        sub.insert(0, "ticker", t)
        write_parquet(sub, d / f"{t}.parquet")
        got.append(f"{t}({sub['Date'].min():%Y-%m-%d}~{sub['Date'].max():%Y-%m-%d})")
        time.sleep(0.5)
    log(f"[改名新代码] 新写 {got} · 无数据 {missing}")
    return {"want": len(want), "written": len(got), "missing": missing}


# ── Tiingo 退市股 ────────────────────────────────────────────────────


def tiingo_tickers():
    import pandas as pd
    import requests

    r = requests.get(TIINGO_TICKERS_ZIP, timeout=120, headers={"User-Agent": UA})
    r.raise_for_status()
    with zipfile.ZipFile(io.BytesIO(r.content)) as z:
        name = next(n for n in z.namelist() if n.endswith(".csv"))
        df = pd.read_csv(z.open(name))
    return df[df["assetType"].astype(str).str.lower() == "stock"]


def plan_tiingo(members, missing: list[str], tt) -> dict:
    """yfinance 无数据的代码 → 能否用 Tiingo 补:代码表里有且日期区间与成分区间重叠。"""
    import pandas as pd

    tt = tt.copy()
    tt["ticker"] = tt["ticker"].astype(str).str.upper()
    plan = {"fetch": [], "no_record": [], "recycled": []}
    for t in sorted(missing):
        iv = members[members["ticker"].map(yf_symbol) == t]
        m_start = iv["start"].min()
        m_end = iv["end"].dropna().max() if iv["end"].notna().all() else date.today().isoformat()
        rec = tt[tt["ticker"] == t]
        if rec.empty:
            plan["no_record"].append(t)
            continue
        s = pd.to_datetime(rec["startDate"], errors="coerce").min()
        e = pd.to_datetime(rec["endDate"], errors="coerce").max()
        if pd.isna(s) or pd.isna(e) or e.strftime("%Y-%m-%d") < m_start or s.strftime("%Y-%m-%d") > m_end:
            plan["recycled"].append({"ticker": t, "member": [m_start, m_end],
                                     "tiingo": [str(s)[:10], str(e)[:10]]})
            continue
        plan["fetch"].append({"ticker": t, "member": [m_start, m_end], "tiingo": [str(s)[:10], str(e)[:10]]})
    return plan


def download_tiingo(out: Path, respect: bool, per_hour: int, limit: int | None = None) -> dict:
    import pandas as pd
    import requests
    from dotenv import dotenv_values

    token = os.getenv("TIINGO_TOKEN") or dotenv_values(Path(config.BASE_DIR) / ".env").get("TIINGO_TOKEN")
    if not token:
        raise RuntimeError("没有 TIINGO_TOKEN")
    missing = json.loads((out / "yf_missing.json").read_text(encoding="utf-8"))
    plan = plan_tiingo(load_members(out), missing, tiingo_tickers())
    (out / "tiingo_plan.json").write_text(json.dumps(plan, ensure_ascii=False, indent=1), encoding="utf-8")
    d = out / "prices_tiingo"
    todo = [p for p in plan["fetch"] if not (d / f"{p['ticker']}.parquet").exists()][:limit]
    log(f"[Tiingo] yfinance 无数据 {len(missing)} 个:可补 {len(plan['fetch'])}(待下载 {len(todo)})、"
        f"代码表无记录 {len(plan['no_record'])}、疑似代码复用 {len(plan['recycled'])};每小时最多 {per_hour} 次")
    interval = 3600 / max(1, per_hour)
    hdr = {"Authorization": f"Token {token}", "Content-Type": "application/json", "User-Agent": UA}
    got, short, failed = 0, [], []
    for i, p in enumerate(todo, 1):
        wait_scheduler(respect)
        t0 = time.time()
        try:
            r = requests.get(f"https://api.tiingo.com/tiingo/daily/{p['ticker']}/prices", headers=hdr,
                             params={"startDate": PRICE_START, "format": "json"}, timeout=60)
            if r.status_code == 429:
                log("· Tiingo 限额,等 1 小时")
                time.sleep(3600)
                continue
            r.raise_for_status()
            rows = r.json()
        except Exception as e:  # noqa: BLE001
            failed.append({"ticker": p["ticker"], "error": str(e)[:100]})
            rows = []
        if rows:
            df = pd.DataFrame(rows)
            df.insert(0, "ticker", p["ticker"])
            write_parquet(df, d / f"{p['ticker']}.parquet")
            got += 1
            last = str(df["date"].max())[:10]
            m_end = p["member"][1]
            if last < (datetime.fromisoformat(m_end) - timedelta(days=10)).date().isoformat():
                short.append({"ticker": p["ticker"], "last": last, "member_end": m_end})
        if i % 10 == 0 or i == len(todo):
            log(f"[Tiingo] {i}/{len(todo)} · 新写 {got} · 末日早于调出日 {len(short)} · 失败 {len(failed)}")
        time.sleep(max(0.0, interval - (time.time() - t0)))
    (out / "tiingo_result.json").write_text(json.dumps({"short": short, "failed": failed}, ensure_ascii=False, indent=1),
                                            encoding="utf-8")
    return {"fetch": len(plan["fetch"]), "written": got, "short": len(short), "failed": len(failed),
            "no_record": len(plan["no_record"]), "recycled": len(plan["recycled"])}


def download_tiingo_fix(out: Path, respect: bool, per_hour: int, limit: int | None = None) -> dict:
    """按 arctic_import_us 的拼接规则,仍无数据 / 不完整的股票,用它名下各代码去 Tiingo 补。

    主要是 yfinance 文件其实属于复用同一代码的另一家公司(如 ADT、STI)或只剩一两行(如 AVB、EA)的,
    第一轮 Tiingo 计划只看了 yfinance 完全没数据的代码,漏掉了它们。只请求 Tiingo 代码表里日期和在册区间重叠的。
    """
    import pandas as pd
    import requests
    from dotenv import dotenv_values

    from scripts.arctic_import_us import build
    from services import us_universe as uu

    token = os.getenv("TIINGO_TOKEN") or dotenv_values(Path(config.BASE_DIR) / ".env").get("TIINGO_TOKEN")
    if not token:
        raise RuntimeError("没有 TIINGO_TOKEN")
    b = build(out)
    inst = b["instruments"]
    gaps = inst[inst["status"].isin(["none", "partial"])]
    wins = uu.ticker_windows(b["universe"].replace({"end": {"": None}}))
    tt = tiingo_tickers()
    tt["ticker"] = tt["ticker"].astype(str).str.upper()
    d = out / "prices_tiingo"
    todo, skipped = [], []
    for r in gaps.itertuples():
        g = b["universe"][b["universe"]["instrument"] == r.instrument]
        lo = max(g["start"].min(), uu.SINCE)
        hi = g["end"].max() if (g["end"] != "").all() else date.today().isoformat()
        for t, _ in wins.get(r.instrument, []):
            y = yf_symbol(t)
            if (d / f"{y}.parquet").exists() or any(x["ticker"] == y for x in todo):
                continue
            rec = tt[tt["ticker"] == y]
            ok = ((pd.to_datetime(rec["startDate"], errors="coerce").dt.strftime("%Y-%m-%d") <= hi)
                  & (pd.to_datetime(rec["endDate"], errors="coerce").dt.strftime("%Y-%m-%d") >= lo)).any()
            (todo if ok else skipped).append({"ticker": y, "instrument": r.instrument, "member": [lo, hi]})
    log(f"[Tiingo 补缺] 无数据 / 不完整 {len(gaps)} 只;待请求 {len(todo)} 个代码:{[x['ticker'] for x in todo]};"
        f"Tiingo 代码表无重叠记录 {len(skipped)} 个:{[x['ticker'] for x in skipped]}")
    todo = todo[:limit]
    interval = 3600 / max(1, per_hour)
    hdr = {"Authorization": f"Token {token}", "Content-Type": "application/json", "User-Agent": UA}
    got, failed = [], []
    for i, p in enumerate(todo, 1):
        wait_scheduler(respect)
        t0 = time.time()
        try:
            r = requests.get(f"https://api.tiingo.com/tiingo/daily/{p['ticker']}/prices", headers=hdr,
                             params={"startDate": PRICE_START, "format": "json"}, timeout=60)
            if r.status_code == 429:
                log("· Tiingo 限额,等 1 小时")
                time.sleep(3600)
                continue
            r.raise_for_status()
            rows = r.json()
        except Exception as e:  # noqa: BLE001
            failed.append({"ticker": p["ticker"], "error": str(e)[:100]})
            rows = []
        if rows:
            df = pd.DataFrame(rows)
            df.insert(0, "ticker", p["ticker"])
            write_parquet(df, d / f"{p['ticker']}.parquet")
            got.append(f"{p['ticker']}({str(df['date'].min())[:10]}~{str(df['date'].max())[:10]})")
        log(f"[Tiingo 补缺] {i}/{len(todo)} · 新写 {len(got)} · 失败 {len(failed)}")
        time.sleep(max(0.0, interval - (time.time() - t0)))
    res = {"gaps": len(gaps), "requested": len(todo), "written": got, "failed": failed,
           "no_overlap": [x["ticker"] for x in skipped]}
    (out / "tiingo_fix_result.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    return {k: (len(v) if isinstance(v, list) else v) for k, v in res.items()}


# ── 盘点(只读) ───────────────────────────────────────────────────────


def check(out: Path) -> int:
    import pandas as pd

    mp = out / "sp500" / "members_2016.parquet"
    if not mp.exists():
        print(f"{mp} 不存在")
        return 1
    m = pd.read_parquet(mp)
    rec = json.loads((out / "sp500" / "reconcile.json").read_text(encoding="utf-8"))
    tickers = {yf_symbol(t) for t in m["ticker"]}
    yf_have = {p.stem for p in (out / "prices_yf").glob("*.parquet")} if (out / "prices_yf").exists() else set()
    ti_have = {p.stem for p in (out / "prices_tiingo").glob("*.parquet")} if (out / "prices_tiingo").exists() else set()
    print(f"标普 500 · 2016 年以来代码 {len(tickers)} 个(区间 {len(m)} 条);固定版本最后一天 {rec['fja_last_date']},"
          f"Wikipedia 有而固定版本没有 {rec['in_wiki_not_fja']},反之 {rec['in_fja_not_wiki']}")
    print(f"日线:yfinance {len(yf_have & tickers)} 个,Tiingo {len(ti_have & tickers)} 个,"
          f"都没有 {len(tickers - yf_have - ti_have)} 个")
    pf = out / "tiingo_plan.json"
    if pf.exists():
        plan = json.loads(pf.read_text(encoding="utf-8"))
        print(f"Tiingo 计划:可补 {len(plan['fetch'])},代码表无记录 {plan['no_record'][:10]}…({len(plan['no_record'])}),"
              f"疑似代码复用 {len(plan['recycled'])}")
    size = sum(p.stat().st_size for p in out.rglob("*") if p.is_file())
    print(f"占用 {size / 1e6:.0f} MB")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sets", default="sp500,us_prices", help="逗号分隔:sp500, us_prices, us_tiingo, us_extra, us_tiingo_fix")
    ap.add_argument("--out", default=str(OUT))
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--tiingo-per-hour", type=int, default=30)
    ap.add_argument("--no-respect-schedule", action="store_true")
    ap.add_argument("--limit", type=int, help="测试用:每类最多下载 N 个代码")
    args = ap.parse_args()
    out = Path(args.out)
    if args.check:
        return check(out)
    respect = not args.no_respect_schedule
    sets = [x.strip() for x in args.sets.split(",") if x.strip()]
    t0 = time.time()
    log(f"开始 · {sets} → {out}")
    res = {}
    if "sp500" in sets:
        res["sp500"] = download_sp500(out)
    if "us_prices" in sets:
        res["us_prices"] = download_yf(out, respect, limit=args.limit)
    if "us_extra" in sets:
        res["us_extra"] = download_extra(out, respect)
    if "us_tiingo" in sets:
        res["us_tiingo"] = download_tiingo(out, respect, args.tiingo_per_hour, limit=args.limit)
    if "us_tiingo_fix" in sets:
        res["us_tiingo_fix"] = download_tiingo_fix(out, respect, args.tiingo_per_hour, limit=args.limit)
    res["secs"] = round(time.time() - t0)
    (out / f"manifest_{'_'.join(sets)}.json").write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    log(f"完成 · {json.dumps(res, ensure_ascii=False)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
