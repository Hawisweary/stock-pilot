#!/usr/bin/env python3
"""部署验收脚本(只读):逐项打印 PASS / FAIL / INFO,最后一行汇总。主机按部署说明分阶段运行。

  cd backend && ../venv-quant/bin/python scripts/deploy_verify.py --stage pre       # 拉代码后、重启前
  cd backend && ../venv-quant/bin/python scripts/deploy_verify.py --stage post      # 重启后
  cd backend && ../venv-quant/bin/python scripts/deploy_verify.py --stage evening   # 开盘任务之后(北京 09:35 后)
  cd backend && ../venv-quant/bin/python scripts/deploy_verify.py --stage nextday   # 每日任务之后(北京 15:30 后)
  cd backend && ../venv-quant/bin/python scripts/deploy_verify.py --stage pubtime   # 新闻 / 公告发布时间(迁移 v64)
  cd backend && ../venv-quant/bin/python scripts/deploy_verify.py --stage jump      # Jump 标签回填写入 + 矩阵重建之后
  cd backend && ../venv-quant/bin/python scripts/deploy_verify.py --stage weekly    # 周度任务(北京周日 03:00 起)进行中 / 结束后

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


def job_summary(detail: str) -> str:
    """调度状态里的作业详情:子进程最后一行 JSON({"job":…,"ok":…,"summary":"日期→日期 …"}),
    可能被截断在 300 字而解析不了;取 summary,取不到就原样返回(老格式是纯文本)。"""
    try:
        v = json.loads(detail)
        if isinstance(v, dict) and "summary" in v:
            return str(v.get("summary") or "")
    except Exception:  # noqa: BLE001
        pass
    i = detail.find('"summary"')
    if i >= 0:
        rest = detail[i + len('"summary"'):].lstrip(" :")
        return rest[1:] if rest.startswith('"') else rest
    return detail


def daily_day(now: datetime) -> str:
    """nextday 该看哪天的每日任务:任务每天北京 15:30 起跑,15:30 前看的是前一天那次。

    美西白天已过北京零点,以前直接用"北京今天"去比,12/14 那次两项误报 FAIL。
    """
    d = now.date() if (now.hour, now.minute) >= (15, 30) else now.date() - timedelta(days=1)
    return d.isoformat()


def last_open_day(day: str) -> str:
    """day(含)往前最近一个交易日。"""
    from datetime import date

    from services.trade_calendar import is_trading_day

    d = date.fromisoformat(day)
    for _ in range(30):
        if is_trading_day(d):
            break
        d -= timedelta(days=1)
    return d.isoformat()


def stage_nextday(day: str | None = None) -> None:
    """每日任务之后:日期对、状态与摘要一致;行情不全时不入队新单。"""
    today = day or daily_day(datetime.now(ZoneInfo("Asia/Shanghai")))
    open_day = last_open_day(today)
    check("看哪天的每日任务(北京)", None, f"{today}(最近交易日 {open_day})")
    st = state()
    detail = str(st.get("last_daily_detail") or "")
    status = st.get("last_daily_status")
    check("每日任务状态", None, f"{status} @ {st.get('last_daily_status_at')}:{detail[:300]}")
    summary = job_summary(detail)
    check("每日任务日期", summary.startswith(f"{today}→"), summary[:30])
    from services.scheduler import DAILY_PARTIAL_MARKERS, FAILED_STEPS_MARK

    partial = any(m in detail for m in DAILY_PARTIAL_MARKERS)
    check("状态与摘要一致(行情问题 / 有步骤报错记 partial,否则 ok)", status == ("partial" if partial else "ok"),
          f"status={status} 摘要含问题={partial}")
    i = detail.find(FAILED_STEPS_MARK)
    check("每日任务没有报错的步骤", i < 0, detail[i:i + 200] if i >= 0 else "无")
    conn = ro()
    try:
        q = quotes_last_days(conn, 3)
        check("最近 3 个交易日行情行数", all(n >= 5000 for _, n in q) or None, q)
        ltd = config.latest_trading_date()
        check("最新完整交易日", ltd == open_day or ("当日行情不全" in detail and ltd < open_day),
              f"{ltd}(期望 {open_day})")
        new = conn.execute(
            """SELECT kind, signal_date, execute_date, COUNT(*) FROM portfolio_pending_orders
               WHERE created_at >= ? AND created_at < date(?, '+1 day')
               GROUP BY kind, signal_date, execute_date""",
            (f"{today} 15:30:00", today),
        ).fetchall()
        if "当日行情不全" in detail:
            check("行情不全时没有新单", not new, new or "无")
        else:
            check("新单(signal_date 应为当天)", all(r[1] == today for r in new) if new else None, new or "无")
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


WEEKLY_PRE = ["prune_logs", "earnings_alerts", "disclosure_dates", "us_etf_profile"]
WEEKLY_EXTRA = ["lhb_recent", "etf_pool", "etf_flow", "etf_valuation", "etf_score", "astock_health"]
WEEKLY_MAIN = ["macro", "regime_pipeline", "stock_fund_flow", "v5_metrics", "impute_v5", "data_quality",
               "volatility_forecast", "eps_revision", "risk_flags", "policy_v5", "mood_v5", "v5_scores",
               "tushare_events"]


def parse_job_log(path: Path) -> dict:
    """解析 JobLog 分步日志(时间为北京时间):每步开始时刻、用时、成败;Tushare 子项用时;是否结束。"""
    import re

    steps: dict[str, dict] = {}
    subs: dict[str, dict] = {}
    out = {"start": None, "end": None, "end_line": None, "steps": steps, "subs": subs, "last_line": None}
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        m = re.match(r"(\d\d:\d\d:\d\d)\s+(.*)$", line)
        if not m:
            continue
        t, text = m.groups()
        out["last_line"] = line
        if "weekly 开始" in text:  # 同一天重跑:以最后一次为准
            steps.clear(); subs.clear(); out.update(start=t, end=None, end_line=None)
        elif "weekly 结束" in text:
            out.update(end=t, end_line=text.strip("═ "))
        elif (r := re.match(r"▶ (\S+) 开始", text)):
            steps[r.group(1)] = {"start": t, "secs": None, "ok": None}
        elif (r := re.match(r"([✓✗]) (\S+) (\d+)s ?(.*)", text)):
            d = steps.setdefault(r.group(2), {"start": None})
            d.update(secs=int(r.group(3)), ok=r.group(1) == "✓", detail=r.group(4)[:120])
        elif (r := re.match(r"· tushare (\S+) 开始", text)):
            subs[r.group(1)] = {"start": t, "secs": None}
        elif (r := re.match(r"· tushare (\S+) (\d+)s ?(.*)", text)):
            subs.setdefault(r.group(1), {"start": None}).update(secs=int(r.group(2)), detail=r.group(3)[:100])
    return out


def stage_weekly(day: str | None = None) -> None:
    """P15 周度任务:分步用时(给 12/12 第三批逐股提速用)、龙虎榜一步 1 分钟内、ETF 四步和接口巡检跑到、状态。

    进行中也可以跑:没结束时只报告到哪一步,不因后面的步骤没跑判 FAIL。
    """
    day = day or cn_today()
    path = ROOT / "data" / "logs" / f"weekly_{day.replace('-', '')}.log"
    if not path.exists():
        check("周度分步日志", False, f"{path} 不存在(北京 {day} 03:00 后应生成)")
        return
    lg = parse_job_log(path)
    st = lg["steps"]
    done = lg["end"] is not None
    check("周度分步日志", lg["start"] is not None, f"{path.name} · 北京 {lg['start']} 开始 · "
          + (f"{lg['end']} 结束({lg['end_line']})" if done else f"进行中,最后一行:{lg['last_line']}"))
    running = [k for k, v in st.items() if v.get("secs") is None]
    if running:
        check("正在跑的步骤", None, f"{running[-1]}(北京 {st[running[-1]]['start']} 开始)")
    for group, names in (("前置", WEEKLY_PRE), ("轻量", WEEKLY_EXTRA), ("V5 主流程", WEEKLY_MAIN)):
        cells = []
        for n in names:
            v = st.get(n)
            cells.append(f"{n}=未到" if v is None else f"{n}=跑中" if v.get("secs") is None
                         else f"{n}={'✓' if v['ok'] else '✗'}{v['secs']}s")
        check(f"用时 · {group}", None, " ".join(cells))
    if lg["subs"]:
        check("用时 · Tushare 事件子项", None, " ".join(
            f"{k}={'跑中' if v.get('secs') is None else str(v['secs']) + 's'}" for k, v in lg["subs"].items()))
    failed = {k: v.get("detail") for k, v in st.items() if v.get("ok") is False}
    check("失败的步骤", None, failed or "无")

    lhb = st.get("lhb_recent")
    if lhb is None or lhb.get("secs") is None:
        check("lhb_recent 1 分钟内跑完", None if lhb is None and not done else False, "还没跑到" if lhb is None else "进行中")
    else:
        check("lhb_recent 1 分钟内跑完", lhb["ok"] and lhb["secs"] <= 60, f"{'✓' if lhb['ok'] else '✗'} {lhb['secs']}s {lhb.get('detail', '')}")
    reached = [n for n in WEEKLY_EXTRA if st.get(n, {}).get("secs") is not None]
    if len(reached) == len(WEEKLY_EXTRA) or done or "macro" in st:
        check("ETF 四步 + 接口巡检都跑到", len(reached) == len(WEEKLY_EXTRA),
              f"跑完 {reached}" + ("" if len(reached) == len(WEEKLY_EXTRA) else f",缺 {[n for n in WEEKLY_EXTRA if n not in reached]}"))
    if done or "tushare_events" in st:
        check("V5 主流程跑到 tushare_events", "tushare_events" in st, "已开始" if "tushare_events" in st else "没跑到")

    conn = ro()
    try:
        ltd = conn.execute("SELECT MAX(trade_date) FROM stock_daily_quotes").fetchone()[0]
        for tb in ("lhb_daily", "lhb_market_daily"):
            mx = conn.execute(f"SELECT MAX(trade_date) FROM {tb}").fetchone()[0]
            if lhb and lhb.get("ok"):
                check(f"{tb} 最新日期跟上最新交易日", (mx or "")[:10] >= (ltd or "")[:10], f"{mx}(最新交易日 {ltd})")
            else:
                check(f"{tb} 最新日期", None, f"{mx}(最新交易日 {ltd})")
        for tb, col in (("earnings_express", "ann_date"), ("earnings_forecast", "ann_date"), ("etf_score", "trade_date")):
            try:
                check(f"{tb} 最新 {col}", None, conn.execute(f"SELECT MAX({col}) FROM {tb}").fetchone()[0])
            except sqlite3.Error as e:
                check(f"{tb} 最新 {col}", None, e)
    finally:
        conn.close()

    s = state()
    status, at = s.get("last_weekly_status"), s.get("last_weekly_status_at")
    if done or (at or "") >= f"{day} 03:00":
        check("last_weekly_status(本次)", status in ("ok", "partial", "timeout"),
              f"{status} @ {at}(timeout = 撞 6 小时上限,逐股段太慢,属预期;failed 要看)· {str(s.get('last_weekly_detail'))[:200]}")
    else:
        check("last_weekly_status(上次)", None, f"{status} @ {at};本次还没结束")
    check("last_weekly_sync_date", None, s.get("last_weekly_sync_date"))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage", required=True, choices=["pre", "post", "evening", "nextday", "pubtime", "jump", "weekly"])
    ap.add_argument("--date", default=None, help="weekly / nextday:北京日期 YYYY-MM-DD(默认 weekly=北京今天;nextday=最近一次 15:30 那天)")
    args = ap.parse_args()
    print(f"== deploy_verify {args.stage} · {datetime.now():%Y-%m-%d %H:%M %Z} · 北京 {cn_today()} · db={config.DB_PATH}")
    {"pre": stage_pre, "post": stage_post, "evening": stage_evening, "nextday": lambda: stage_nextday(args.date),
     "pubtime": stage_pubtime, "jump": stage_jump,
     "weekly": lambda: stage_weekly(args.date)}[args.stage]()
    n_fail = sum(1 for t, _, _ in _results if t == "FAIL")
    n_pass = sum(1 for t, _, _ in _results if t == "PASS")
    print(f"== 汇总:PASS {n_pass} · FAIL {n_fail} · INFO {len(_results) - n_pass - n_fail}")
    return 1 if n_fail else 0


if __name__ == "__main__":
    raise SystemExit(main())
