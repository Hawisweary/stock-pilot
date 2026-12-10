"""同步 Tushare IPO 新股列表，自动入库并触发 onboard。

Tushare new_share 接口在每日 19 点左右更新，返回新股上网发行/上市日期。
本脚本默认取最近 30 天，把已上市（issue_date 不晚于北京今天）且库里没有的股票写入 stocks 表，
然后走 onboard 流程（fetch → factor → batch-fill）。
Tushare 对已排期未上市的新股也会给 issue_date,所以要和今天比,不能只看非空。
`--dry-run` 只列出会加哪些,不写库、不 onboard。
"""
from __future__ import annotations

import argparse
import sqlite3
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config
from services.onboard_service import register_stock, run_onboard_job
from services.tushare_adapter import fetch_new_share


def _today_cn() -> date:
    """北京今天(调度器按北京时间跑;手动在美西跑也不会差一天)。"""
    return datetime.now(ZoneInfo("Asia/Shanghai")).date()


def _strip_suffix(ts_code: str) -> str:
    return ts_code.split(".")[0]


def _market_from_code(code: str) -> str:
    if code.startswith("6"):
        return "SH"
    if code.startswith(("0", "3")):
        return "SZ"
    if code.startswith(("4", "8", "92", "93")):
        return "BJ"
    return "A"


def sync_new_shares(
    conn: sqlite3.Connection,
    start: str | None = None,
    end: str | None = None,
    auto_onboard: bool = True,
    dry_run: bool = False,
    today: date | None = None,
) -> dict:
    today = today or _today_cn()
    if end is None:
        end = today.strftime("%Y%m%d")
    if start is None:
        start = (today - timedelta(days=30)).strftime("%Y%m%d")

    new_shares = fetch_new_share(start_date=start, end_date=end)
    # 只保留已上市的:issue_date(上市日,YYYY-MM-DD)不晚于今天
    today_iso = today.isoformat()
    listed = [s for s in new_shares if s.get("issue_date") and str(s["issue_date"])[:10] <= today_iso]
    pending = len([s for s in new_shares if s.get("issue_date") and str(s["issue_date"])[:10] > today_iso])

    existing_codes = {
        r[0] for r in conn.execute("SELECT code FROM stocks").fetchall()
    }

    added: list[dict] = []
    skipped: list[dict] = []
    for s in listed:
        code = _strip_suffix(s["ts_code"])
        if code in existing_codes:
            skipped.append({"code": code, "name": s["name"], "issue_date": s["issue_date"]})
            continue
        market = _market_from_code(code)
        if dry_run:
            added.append({"code": code, "name": s["name"], "market": market, "issue_date": s["issue_date"]})
            existing_codes.add(code)
            continue
        reg = register_stock(code, market, skip_existing=True)
        if reg.get("status") in ("added", "reactivated") and reg.get("stock_id"):
            # 更新名称（register_stock 默认用 code 占位）
            conn.execute(
                "UPDATE stocks SET name=?, list_date=?, updated_at=datetime('now') WHERE id=?",
                (s["name"], s["issue_date"], reg["stock_id"]),
            )
            conn.commit()
            added.append({
                "code": code,
                "name": s["name"],
                "stock_id": reg["stock_id"],
                "issue_date": s["issue_date"],
            })
        else:
            skipped.append({"code": code, "name": s["name"], "issue_date": s["issue_date"], "reason": reg.get("reason")})

    onboard_result: dict | None = None
    if added and auto_onboard and not dry_run:
        stock_ids = [a["stock_id"] for a in added]
        payload = {
            "market": "A",
            "stock_ids": stock_ids,
            "registered": added,
            "auto_score": config.AUTO_SCORE_ON_FETCH,
            "score_mode": config.ONBOARD_SCORE_MODE,
            "fetch_parallel": config.FETCH_PARALLEL,
            "skip_existing": True,
        }
        onboard_result = run_onboard_job(payload)

    return {
        "range": f"{start}~{end}",
        "dry_run": dry_run,
        "listed_total": len(listed),
        "not_yet_listed": pending,
        "added": len(added),
        "skipped": len(skipped),
        "added_stocks": added,
        "skipped_stocks": skipped[:10],
        "onboard": onboard_result,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--start-date", type=str, default=None, help="开始日期 YYYYMMDD")
    parser.add_argument("--end-date", type=str, default=None, help="结束日期 YYYYMMDD")
    parser.add_argument("--days", type=int, default=30, help="默认取最近 N 天")
    parser.add_argument("--no-onboard", action="store_true", help="只入库，不触发 onboard")
    parser.add_argument("--dry-run", action="store_true", help="只列出会加哪些,不写库")
    args = parser.parse_args()

    today = _today_cn()
    end = args.end_date or today.strftime("%Y%m%d")
    start = args.start_date or (today - timedelta(days=args.days)).strftime("%Y%m%d")

    conn = sqlite3.connect(config.DB_PATH)
    try:
        result = sync_new_shares(conn, start=start, end=end, auto_onboard=not args.no_onboard,
                                 dry_run=args.dry_run, today=today)
    finally:
        conn.close()

    print(result)


if __name__ == "__main__":
    main()
