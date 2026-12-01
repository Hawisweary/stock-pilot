#!/usr/bin/env python3
"""同步上交所 ETF 期权(合约、日线)、标的 ETF 日线、Shibor,并计算波动率温度(D28 第 4 条)。

每日任务:最近 5 个交易日(重复跑幂等)
  python scripts/tushare_sync_options.py --days 5
首次回补(50ETF 期权 2015-02-09 起,约 2900 个交易日、每天 1 次期权日线调用,约 20–30 分钟):
  python scripts/tushare_sync_options.py --start 20150209
只重算温度(不拉数据):
  python scripts/tushare_sync_options.py --compute-only --recompute

原始数据只在本地使用,不外发(Tushare 条款)。
"""
from __future__ import annotations

import argparse
import sqlite3
import sys
import time
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config  # noqa: E402
from services.vol_temperature import UNDERLYINGS, compute_vol_temperature, ensure_tables  # noqa: E402

CONTRACT_FIELDS = (
    "ts_code,name,per_unit,opt_code,call_put,exercise_type,exercise_price,"
    "maturity_date,list_date,delist_date"
)


def _iso(d: str | None) -> str | None:
    d = str(d or "")
    return f"{d[:4]}-{d[4:6]}-{d[6:8]}" if len(d) == 8 else None


def _num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return None if f != f else f


def _trading_days(start: str, end: str) -> list[str]:
    from services.tushare_adapter import _pro, _throttle

    _throttle()
    df = _pro().trade_cal(exchange="SSE", start_date=start, end_date=end, is_open="1")
    return sorted(df["cal_date"].astype(str).tolist()) if df is not None and not df.empty else []


def sync_contracts(conn: sqlite3.Connection) -> int:
    """按标的分别拉合约表(单次返回有上限,按标的拆开;到上限时用 offset 翻页)。"""
    from services.tushare_adapter import _pro, _throttle

    pro = _pro()
    total = 0
    for oc in UNDERLYINGS:
        offset = 0
        while True:
            _throttle()
            df = pro.opt_basic(exchange="SSE", opt_code=oc, fields=CONTRACT_FIELDS, limit=5000, offset=offset)
            if df is None or df.empty:
                break
            rows = [
                (
                    r.ts_code, r.opt_code, r.name, r.call_put, _num(r.exercise_price), _num(r.per_unit),
                    r.exercise_type, _iso(r.list_date), _iso(r.maturity_date), _iso(r.delist_date),
                )
                for r in df.itertuples()
            ]
            conn.executemany(
                """INSERT INTO option_contracts
                   (ts_code, opt_code, name, call_put, exercise_price, per_unit, exercise_type,
                    list_date, maturity_date, delist_date, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,datetime('now'))
                   ON CONFLICT(ts_code) DO UPDATE SET
                     opt_code=excluded.opt_code, name=excluded.name, call_put=excluded.call_put,
                     exercise_price=excluded.exercise_price, per_unit=excluded.per_unit,
                     exercise_type=excluded.exercise_type, list_date=excluded.list_date,
                     maturity_date=excluded.maturity_date, delist_date=excluded.delist_date,
                     updated_at=datetime('now')""",
                rows,
            )
            conn.commit()
            total += len(rows)
            if len(df) < 5000:
                break
            offset += 5000
    return total


def sync_option_daily(conn: sqlite3.Connection, days: list[str]) -> int:
    """按交易日拉上交所全部期权日线(每天一次调用),只留合约表里有的标的。"""
    from services.tushare_adapter import _pro, _throttle

    pro = _pro()
    known = {r[0] for r in conn.execute("SELECT ts_code FROM option_contracts")}
    total = 0
    for i, d in enumerate(days, 1):
        for attempt in range(3):
            try:
                _throttle()
                df = pro.opt_daily(
                    trade_date=d, exchange="SSE",
                    fields="ts_code,trade_date,close,settle,pre_settle,vol,amount,oi",
                )
                break
            except Exception as e:  # 限流 / 网络抖动:退避重试
                if attempt == 2:
                    print(f"[期权日线] {d} 失败: {str(e)[:80]}")
                    df = None
                time.sleep(2 * (attempt + 1))
        if df is None or df.empty:
            continue
        rows = [
            (r.ts_code, _iso(r.trade_date), _num(r.close), _num(r.settle), _num(r.pre_settle),
             _num(r.vol), _num(r.amount), _num(r.oi))
            for r in df.itertuples() if r.ts_code in known
        ]
        conn.executemany(
            """INSERT OR REPLACE INTO option_daily_quotes
               (ts_code, trade_date, close, settle, pre_settle, vol, amount, oi) VALUES (?,?,?,?,?,?,?,?)""",
            rows,
        )
        conn.commit()
        total += len(rows)
        if i % 100 == 0:
            print(f"[期权日线] {i}/{len(days)} {d} 累计 {total} 行", flush=True)
            try:
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            except sqlite3.OperationalError:
                pass
    return total


def sync_underlying(conn: sqlite3.Connection, start: str, end: str) -> int:
    from services.tushare_adapter import _pro, _throttle

    pro = _pro()
    total = 0
    for und, _name in UNDERLYINGS.values():
        _throttle()
        df = pro.fund_daily(ts_code=und, start_date=start, end_date=end,
                            fields="ts_code,trade_date,close,pre_close,pct_chg")
        if df is None or df.empty:
            continue
        rows = [(r.ts_code, _iso(r.trade_date), _num(r.close), _num(r.pre_close), _num(r.pct_chg))
                for r in df.itertuples()]
        conn.executemany(
            "INSERT OR REPLACE INTO option_underlying_daily (ts_code, trade_date, close, pre_close, pct_chg) "
            "VALUES (?,?,?,?,?)",
            rows,
        )
        conn.commit()
        total += len(rows)
    return total


def sync_shibor(conn: sqlite3.Connection, start: str, end: str) -> int:
    """Shibor 单次返回条数有限,按年分段拉。"""
    from services.tushare_adapter import _pro, _throttle

    pro = _pro()
    total = 0
    y0, y1 = int(start[:4]), int(end[:4])
    for y in range(y0, y1 + 1):
        s, e = max(start, f"{y}0101"), min(end, f"{y}1231")
        _throttle()
        df = pro.shibor(start_date=s, end_date=e)
        if df is None or df.empty:
            continue
        rows = [
            (_iso(r["date"]), _num(r.get("on")), _num(r.get("1w")), _num(r.get("2w")), _num(r.get("1m")),
             _num(r.get("3m")), _num(r.get("6m")), _num(r.get("9m")), _num(r.get("1y")))
            for _, r in df.iterrows()
        ]
        conn.executemany(
            'INSERT OR REPLACE INTO shibor_daily (trade_date, "on", w1, w2, m1, m3, m6, m9, y1) '
            "VALUES (?,?,?,?,?,?,?,?,?)",
            rows,
        )
        conn.commit()
        total += len(rows)
    return total


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=5, help="最近 N 个交易日(默认 5)")
    ap.add_argument("--start", help="回补起始日 YYYYMMDD(给了就忽略 --days)")
    ap.add_argument("--end", help="回补结束日 YYYYMMDD(默认今天)")
    ap.add_argument("--compute-only", action="store_true", help="不拉数据,只算温度")
    ap.add_argument("--recompute", action="store_true", help="区间内已算过的日子也重算")
    ap.add_argument("--db", default=config.DB_PATH)
    args = ap.parse_args()

    end = args.end or date.today().strftime("%Y%m%d")
    conn = sqlite3.connect(args.db, timeout=60)
    t0 = time.time()
    try:
        ensure_tables(conn)
        if args.start:
            days = _trading_days(args.start, end)
        else:
            look = (date.today() - timedelta(days=int(args.days * 1.6) + 10)).strftime("%Y%m%d")
            days = _trading_days(look, end)[-args.days:]
        if not days:
            print("没有交易日")
            return 0
        if not args.compute_only:
            # rv20 要往前多 40 个自然日的标的行情;Shibor 同理
            pad = (date.fromisoformat(_iso(days[0])) - timedelta(days=40)).strftime("%Y%m%d")
            n_c = sync_contracts(conn)
            n_q = sync_option_daily(conn, days)
            n_u = sync_underlying(conn, pad, end)
            n_s = sync_shibor(conn, pad, end)
            print(f"[期权] 合约 {n_c} · 日线 {n_q} 行 · 标的 {n_u} 行 · Shibor {n_s} 行")
        todo = [_iso(d) for d in days] if (args.recompute or not args.start) else None
        r = compute_vol_temperature(conn, dates=todo)
        latest = conn.execute(
            "SELECT opt_code, trade_date, round(iv30*100,1), round(iv30_pctl,0), round(rv20*100,1) "
            "FROM vol_temperature_daily WHERE trade_date=(SELECT MAX(trade_date) FROM vol_temperature_daily)"
        ).fetchall()
        print(f"[波动率温度] 计算 {r} · 最新 {latest} · {time.time() - t0:.0f}s")
    finally:
        try:
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except sqlite3.OperationalError:
            pass
        conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
