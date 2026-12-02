#!/usr/bin/env python3
"""部署验收脚本(只读):逐项打印 PASS / FAIL / INFO,最后一行汇总。主机按部署说明分阶段运行。

  cd backend && ../venv-quant/bin/python scripts/deploy_verify.py --stage pre       # 拉代码后、重启前
  cd backend && ../venv-quant/bin/python scripts/deploy_verify.py --stage post      # 重启后
  cd backend && ../venv-quant/bin/python scripts/deploy_verify.py --stage evening   # 开盘任务之后(北京 09:35 后)
  cd backend && ../venv-quant/bin/python scripts/deploy_verify.py --stage nextday   # 每日任务之后(北京 15:30 后)
  cd backend && ../venv-quant/bin/python scripts/deploy_verify.py --stage pubtime   # 新闻 / 公告发布时间(迁移 v64)
  cd backend && ../venv-quant/bin/python scripts/deploy_verify.py --stage jump      # Jump 标签回填写入 + 矩阵重建之后

只用只读连接打开数据库,只发 GET 请求,不改任何东西。退出码:有 FAIL 为 1,否则 0。
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
API = os.getenv("AFR_VERIFY_API", "http://127.0.0.1:8800")
_results: list[tuple[str, str, str]] = []


def check(name: str, ok: bool | None, detail: object = "") -> None:
    tag = "INFO" if ok is None else ("PASS" if ok else "FAIL")
    _results.append((tag, name, str(detail)))
    print(f"[{tag}] {name}: {detail}", flush=True)


def cn_today() -> str:
    return datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat()


def ro() -> sqlite3.Connection:
    return sqlite3.connect(f"file:{config.DB_PATH}?mode=ro", uri=True, timeout=30)


def state() -> dict:
    p = ROOT / "data" / "scheduler_state.json"
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception as e:  # noqa: BLE001
        check("scheduler_state.json", False, e)
        return {}


def http_get(path: str, timeout: int = 30) -> tuple[int, str]:
    try:
        with urllib.request.urlopen(API + path, timeout=timeout) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, ""
    except Exception as e:  # noqa: BLE001
        return 0, str(e)[:120]


def quotes_last_days(conn: sqlite3.Connection, n: int = 5) -> list[tuple[str, int]]:
    return conn.execute(
        """SELECT trade_date, COUNT(close) FROM stock_daily_quotes
           WHERE trade_date IN (SELECT DISTINCT trade_date FROM stock_daily_quotes ORDER BY trade_date DESC LIMIT ?)
           GROUP BY trade_date ORDER BY trade_date DESC""",
        (n,),
    ).fetchall()


# ── 阶段 ─────────────────────────────────────────────────────────────


def stage_pre() -> None:
    """新代码能导入、关键函数在;读库看最新完整交易日和待执行订单。"""
    try:
        from services import scheduler as sch

        check("每日任务 partial 判定", sch.daily_ok("x") and not sch.daily_ok("⚠️当日行情不全(13行)"),
              "daily_ok / DAILY_PARTIAL_MARKERS")
        check("行情完整性检查函数", hasattr(sch, "_quotes_incomplete"), "_quotes_incomplete")
    except Exception as e:  # noqa: BLE001
        check("导入 scheduler", False, e)
    try:
        from services.trade_pricing import open_prices_ready  # noqa: F401

        check("开盘价就绪判断", True, "trade_pricing.open_prices_ready")
    except Exception as e:  # noqa: BLE001
        check("开盘价就绪判断", False, e)
    try:
        from services.lhb_sync import sync_lhb_recent_days  # noqa: F401
        import inspect

        from services import v5_data_sync

        check("龙虎榜周度改为按日拉", "sync_lhb_recent_days" in inspect.getsource(v5_data_sync.sync_v5_weekly),
              "sync_v5_weekly → lhb_recent")
    except Exception as e:  # noqa: BLE001
        check("龙虎榜周度改为按日拉", False, e)
    try:
        from services.regime_jump import backfill_jump_walkforward  # noqa: F401
        from services.regime_validation import load_jump_regime_rows  # noqa: F401

        check("Jump 逐日回填函数", True, "regime_jump.backfill_jump_walkforward")
    except Exception as e:  # noqa: BLE001
        check("Jump 逐日回填函数", False, e)
    try:
        import logging

        from services.logger import JsonFormatter

        out = JsonFormatter().format(logging.LogRecord("t", 30, "f", 1, "failed: %s", (RuntimeError("x"),), None))
        check("JSON 日志修复", json.loads(out).get("msg") == "failed: x", out[:120])
    except Exception as e:  # noqa: BLE001
        check("JSON 日志修复", False, e)

    conn = ro()
    try:
        ltd = config.latest_trading_date()
        q = quotes_last_days(conn)
        check("最新完整交易日(新口径)", None, f"{ltd};最近 5 个交易日行数 {q}")
        top = max((n for _, n in q), default=0)
        expect = next((d for d, n in q if n > 0 and n * 2 >= top), None)
        check("最新完整交易日 = 最近一个行数不少于最多那天一半的日子", ltd == expect, f"{ltd}(期望 {expect})")
        pend = conn.execute(
            """SELECT execute_date, kind, COUNT(*) FROM portfolio_pending_orders
               WHERE status='pending' GROUP BY execute_date, kind ORDER BY execute_date"""
        ).fetchall()
        check("待执行订单", None, pend or "无")
        jm = conn.execute(
            "SELECT COALESCE(model_version,''), COUNT(*), MIN(trade_date), MAX(trade_date) "
            "FROM market_regime_jump_daily GROUP BY 1"
        ).fetchall()
        check("Jump 标签现状", None, jm)
    finally:
        conn.close()


def stage_post() -> None:
    """重启后:接口 200;波动率温度两个标的;JSON 日志新行是新格式。"""
    for p in ["/api/health", "/api/dashboard/overview", "/api/stocks?limit=3", "/api/portfolio/portfolios"]:
        code, _ = http_get(p)
        check(f"GET {p}", code == 200, code)
    code, body = http_get("/api/market/vol-temperature?days=20")
    try:
        items = json.loads(body).get("items") or []
        brief = [(x["opt_code"], x["latest"]["trade_date"], x["latest"].get("temperature")) for x in items]
    except Exception:  # noqa: BLE001
        items, brief = [], body[:80]
    check("GET /api/market/vol-temperature?days=20", code == 200 and len(items) == 2, f"{code} {brief}")

    log = ROOT / "backend" / "logs" / "afr.log"
    try:
        lines = log.read_text(encoding="utf-8", errors="replace").splitlines()[-300:]
        new = old = bad = 0
        for ln in lines:
            try:
                d = json.loads(ln)
            except Exception:  # noqa: BLE001
                bad += 1
                continue
            if "levelno" in d or "args" in d:
                old += 1
            else:
                new += 1
        last_new = None
        for ln in reversed(lines):
            try:
                d = json.loads(ln)
            except Exception:  # noqa: BLE001
                continue
            last_new = "levelno" not in d and "args" not in d
            break
        # 重启后不一定马上有新日志行,这里只作参考;修复是否生效看 nextday 的 Logging error 次数
        check("afr.log 最新一行是新格式", True if last_new else None,
              f"最近 {len(lines)} 行:新格式 {new}、旧格式 {old}、无法解析 {bad}")
    except FileNotFoundError:
        check("afr.log", None, f"{log} 不存在")


def stage_evening() -> None:
    """开盘任务之后:执行日为今天的成交都用今天的开盘价(quote_date == trade_date)。"""
    today = cn_today()
    st = state()
    check("开盘任务状态", st.get("last_morning_status") == "ok",
          f"{st.get('last_morning_status')} @ {st.get('last_morning_status_at')}:{str(st.get('last_morning_detail'))[:300]}")
    conn = ro()
    try:
        rows = conn.execute(
            """SELECT COUNT(*), SUM(COALESCE(quote_date,'') != trade_date), MIN(quote_date), MAX(quote_date)
               FROM trade_journal WHERE trade_date=?""",
            (today,),
        ).fetchone()
        n, mismatch = rows[0], rows[1] or 0
        if n == 0:
            check(f"{today} 成交", None, "今天没有成交(没有待执行单或已顺延),开盘价修复今天无从验收")
        else:
            check(f"{today} 成交都按当日开盘价", mismatch == 0, f"{n} 笔,quote_date 不等于成交日的 {mismatch} 笔;quote_date 范围 {rows[2]}~{rows[3]}")
        left = conn.execute(
            "SELECT kind, COUNT(*) FROM portfolio_pending_orders WHERE status='pending' AND execute_date<=? GROUP BY kind",
            (today,),
        ).fetchall()
        check("执行日已到但仍待执行(顺延)", None, left or "无")
    finally:
        conn.close()


def stage_nextday() -> None:
    """每日任务之后:日期对、状态与摘要一致;行情不全时不入队新单。"""
    today = cn_today()
    st = state()
    detail = str(st.get("last_daily_detail") or "")
    status = st.get("last_daily_status")
    check("每日任务状态", None, f"{status} @ {st.get('last_daily_status_at')}:{detail[:300]}")
    check("每日任务日期", detail.startswith(f"{today}→"), detail[:30])
    partial = ("行情tushare失败" in detail) or ("当日行情不全" in detail)
    check("状态与摘要一致(行情问题记 partial,否则 ok)", status == ("partial" if partial else "ok"),
          f"status={status} 摘要含行情问题={partial}")
    conn = ro()
    try:
        q = quotes_last_days(conn, 3)
        check("最近 3 个交易日行情行数", all(n >= 5000 for _, n in q) or None, q)
        ltd = config.latest_trading_date()
        check("最新完整交易日", ltd == today or ("当日行情不全" in detail and ltd < today), ltd)
        new = conn.execute(
            """SELECT kind, signal_date, execute_date, COUNT(*) FROM portfolio_pending_orders
               WHERE created_at >= ? GROUP BY kind, signal_date, execute_date""",
            ((datetime.now(ZoneInfo("Asia/Shanghai")) - timedelta(hours=12)).strftime("%Y-%m-%d %H:%M:%S"),),
        ).fetchall()
        if "当日行情不全" in detail:
            check("行情不全时没有新单", not new, new or "无")
        else:
            check("新单(signal_date 应为今天)", all(r[1] == today for r in new) if new else None, new or "无")
    finally:
        conn.close()
    blog = ROOT / ".pids" / "backend.log"
    try:
        txt = blog.read_text(encoding="utf-8", errors="replace")
        check(".pids/backend.log 里 Logging error 次数", None,
              f"{txt.count('--- Logging error ---')}(部署前 32;不再增加即修复生效)")
    except FileNotFoundError:
        check(".pids/backend.log", None, "不存在")


def stage_pubtime() -> None:
    """D21 第 0 步:迁移 v64 已执行、两张表有 pub_time;夜间任务之后应陆续有带时间的新行。"""
    conn = ro()
    try:
        v = conn.execute("SELECT version FROM schema_version WHERE id=1").fetchone()
        check("schema_version >= 64", bool(v) and v[0] >= 64, v[0] if v else None)
        for tb in ("stock_news", "stock_announcements"):
            cols = {r[1] for r in conn.execute(f"PRAGMA table_info({tb})")}
            check(f"{tb}.pub_time 列", "pub_time" in cols, sorted(cols & {"pub_date", "pub_time"}))
            if "pub_time" in cols:
                r = conn.execute(
                    f"SELECT COUNT(*), MIN(pub_time), MAX(pub_time) FROM {tb} WHERE pub_time IS NOT NULL"
                ).fetchone()
                check(f"{tb} 带发布时间的行", None, f"{r[0]} 行,{r[1]} ~ {r[2]}(上线后第一次夜间任务前为 0 属正常)")
    finally:
        conn.close()


def stage_jump() -> None:
    """Jump 历史标签回填写入 + 矩阵重建之后:全样本标签不再被读取,矩阵按新标签重建。"""
    conn = ro()
    try:
        dist = conn.execute(
            "SELECT COALESCE(model_version,''), COUNT(*), MIN(trade_date), MAX(trade_date) "
            "FROM market_regime_jump_daily GROUP BY 1"
        ).fetchall()
        check("Jump 标签分布", None, dist)
        left = conn.execute(
            "SELECT COUNT(*) FROM market_regime_jump_daily WHERE model_version='jump_model_v1' AND trade_date >= '2023-10-20'"
        ).fetchone()[0]
        check("2023-10-20 以后不再有全样本标签 jump_model_v1", left == 0,
              f"{left} 行(2023-07-25 至 2023-10-19 约 57 天窗口不足算不出,保留旧行,读取时已排除)")
        m = conn.execute(
            "SELECT COUNT(*), MAX(as_of_date) FROM strategy_regime_metrics WHERE source='backtest_jump'"
        ).fetchone()
        latest = conn.execute(
            "SELECT COUNT(*) FROM strategy_regime_metrics WHERE source='backtest_jump' AND as_of_date=?", (m[1],)
        ).fetchone()[0] if m[1] else 0
        ltd = conn.execute("SELECT MAX(trade_date) FROM market_regime_jump_daily").fetchone()[0]
        check("Jump L2 矩阵按最新标签日重建", m[1] == ltd and latest > 0,
              f"最新 as_of {m[1]}(Jump 最新标签日 {ltd}),该日 {latest} 格")
    finally:
        conn.close()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage", required=True, choices=["pre", "post", "evening", "nextday", "pubtime", "jump"])
    args = ap.parse_args()
    print(f"== deploy_verify {args.stage} · {datetime.now():%Y-%m-%d %H:%M %Z} · 北京 {cn_today()} · db={config.DB_PATH}")
    {"pre": stage_pre, "post": stage_post, "evening": stage_evening, "nextday": stage_nextday,
     "pubtime": stage_pubtime, "jump": stage_jump}[args.stage]()
    n_fail = sum(1 for t, _, _ in _results if t == "FAIL")
    n_pass = sum(1 for t, _, _ in _results if t == "PASS")
    print(f"== 汇总:PASS {n_pass} · FAIL {n_fail} · INFO {len(_results) - n_pass - n_fail}")
    return 1 if n_fail else 0


if __name__ == "__main__":
    raise SystemExit(main())
