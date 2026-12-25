"""每日自动任务调度 — 收盘后自动跑全流程"""
import logging
import sqlite3
import threading
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from config import DATA_DIR, DB_PATH, latest_trading_date

# 各市场用各自时区触发:A股按北京、美股按美东。裸 datetime.now() 会跟着主机时区
# (如机器在美西 PDT),导致 A股盘后任务错位约15小时——故显式指定时区。
_TZ_CN = ZoneInfo("Asia/Shanghai")
_TZ_US = ZoneInfo("America/New_York")

logger = logging.getLogger(__name__)

# scheduler_state 表的 key —— 记录各触发点最近一次成功执行的日期(YYYY-MM-DD)
_STATE_KEYS = {
    "nightly_fetch": "last_nightly_fetch_date",
    "weekly_sync": "last_weekly_sync_date",
    "technical_retry": "last_technical_retry_date",
    "daily_tasks": "last_daily_tasks_date",
    "morning_tasks": "last_morning_tasks_date",
    "us_daily": "last_us_daily_date",
}


import json
import os

_STATE_FILE = os.path.join(DATA_DIR, "scheduler_state.json")

# ── WAL 看门狗 + 调度子进程登记表 ───────────────────────────────
# 常驻读连接会阻塞被动 checkpoint,WAL 曾在一次卡死的 daily 里涨到 158GB 打爆全站。
# 软顶:超过就主动 TRUNCATE(能收多少收多少)。硬顶:强杀正在跑的调度子进程 + TRUNCATE
# ——止损优先。被杀的那一步未提交事务自动作废(SQLite WAL 语义),已提交步骤全部保留。
_WAL_SOFT_CAP_MB = 512
_WAL_HARD_CAP_MB = 8192
_running_procs: dict = {}          # pid -> {"proc","label","deadline"}
_procs_lock = threading.Lock()


def _wal_mb() -> float:
    try:
        wal_path = DB_PATH + "-wal"
        return os.path.getsize(wal_path) / 1e6 if os.path.exists(wal_path) else 0.0
    except OSError:
        return 0.0


def _kill_proc_tree(proc, label: str) -> bool:
    """强杀子进程及其整个进程组(孙进程 tushare/qlib 也一并带走)。
    子进程以 start_new_session=True 起,自成进程组,os.killpg 才能连根拔。"""
    import signal

    try:
        os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        return True
    except Exception:
        try:
            proc.kill()  # 退化:至少杀直接子进程
            return True
        except Exception as e:
            logger.warning("[看门狗] 杀 %s 失败: %s", label, e)
            return False


def _kill_running_jobs(reason: str) -> list[str]:
    killed = []
    with _procs_lock:
        for pid, info in list(_running_procs.items()):
            if _kill_proc_tree(info["proc"], info["label"]):
                killed.append(f"{info['label']}(pid={pid})")
    if killed:
        logger.error("[看门狗] %s → 强杀: %s", reason, ", ".join(killed))
    return killed


def _wal_watchdog_loop():
    """独立线程,每 60s 巡检两件事——不受调度主循环在 subprocess 阻塞期间无法自查的影响
    (那正是上次 WAL 涨到 158GB 无人干预的根因):
    ① WAL:软顶主动 TRUNCATE;硬顶强杀在跑作业再 TRUNCATE。
    ② 作业超时:communicate(timeout) 这次实测未能杀掉 6h 的作业,故用独立 deadline 巡检兜底
       ——任何登记作业超过 deadline 就 killpg 整个进程组(可靠,不依赖 communicate 行为)。"""
    import database as _db

    while True:
        time.sleep(60)
        try:
            # ② 超时兜底:先查有没有作业跑过头
            now = time.time()
            overdue = []
            with _procs_lock:
                for pid, info in list(_running_procs.items()):
                    if now > info["deadline"]:
                        overdue.append(info)
            for info in overdue:
                _kill_proc_tree(info["proc"], info["label"])
                logger.error(
                    "[看门狗] 作业 %s 超时(>%ds)→ 强杀进程组",
                    info["label"], info["deadline_sec"],
                )

            # ① WAL 上限
            wal = _wal_mb()
            if wal >= _WAL_HARD_CAP_MB:
                _kill_running_jobs(f"WAL={wal:.0f}MB≥硬顶{_WAL_HARD_CAP_MB}MB")
                time.sleep(2)  # 等写进程真正退出,TRUNCATE 才能拿到无写者的库
                r = _db.checkpoint("TRUNCATE", wal_threshold_mb=0)
                logger.error("[看门狗] 硬顶后 TRUNCATE: %s", r)
            elif wal >= _WAL_SOFT_CAP_MB:
                r = _db.checkpoint("TRUNCATE", wal_threshold_mb=0)
                if not r.get("skipped"):
                    logger.info("[看门狗] 软顶 TRUNCATE (WAL=%.0fMB): %s", wal, r)
        except Exception as e:
            logger.warning("[看门狗] 检查失败: %s", e)


def _write_state_file(state: dict) -> None:
    tmp = _STATE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False)
    os.replace(tmp, _STATE_FILE)  # 原子替换,避免半截文件


def _load_state() -> dict[str, str]:
    """从 JSON 文件加载触发点执行日期。与主库锁解耦:批任务持锁数分钟也不影响状态读写,
    彻底断掉"状态存不下→任务每次重启重跑→再持锁"的死循环。文件缺失时一次性从旧 DB 表迁移。"""
    try:
        if os.path.isfile(_STATE_FILE):
            with open(_STATE_FILE, encoding="utf-8") as f:
                return {str(k): str(v or "") for k, v in json.load(f).items()}
    except Exception as e:
        logger.warning("[Scheduler] 读状态文件失败(按空继续): %s", e)
    # 迁移:旧 scheduler_state 表 → 文件(仅首次,拿不到锁就算了下次再迁)
    try:
        conn = sqlite3.connect(DB_PATH, timeout=5)
        try:
            rows = conn.execute("SELECT key, value FROM scheduler_state").fetchall()
            st = {k: v or "" for k, v in rows}
            if st:
                _write_state_file(st)
            return st
        finally:
            conn.close()
    except Exception:
        return {}


def _save_state(key: str, value: str) -> None:
    """持久化触发点执行日期到 JSON 文件(不碰 DB→批任务持锁也能落地)；失败只记日志。"""
    try:
        state: dict = {}
        if os.path.isfile(_STATE_FILE):
            try:
                with open(_STATE_FILE, encoding="utf-8") as f:
                    state = json.load(f)
            except Exception:
                state = {}
        state[key] = value
        _write_state_file(state)
    except Exception as e:
        logger.warning("[Scheduler] 保存调度状态失败 %s=%s: %s", key, value, e)


def _status_from_output(out: str) -> str:
    """子进程最后一行 JSON 里 ok=False → partial(跑完了但有步骤失败);解析不了按 ok。"""
    try:
        return "ok" if json.loads(out).get("ok", True) else "partial"
    except Exception:
        return "ok"


def _status_from_error(e: Exception) -> str:
    return "timeout" if "timeout" in str(e).lower() or "exit=-9" in str(e) else "failed"


def _clip_detail(detail: str, limit: int = 4000) -> str:
    """状态文件里的作业摘要:平时整段保存(每日任务约 1200 字);太长才掐掉中间,头尾都留。

    以前只留前 300 字:JSON 被截断解析不了,行情之后各步的结果也都看不到。
    """
    s = detail or ""
    if len(s) <= limit:
        return s
    half = limit // 2
    return f"{s[:half]} …(省略 {len(s) - 2 * half} 字)… {s[-half:]}"


def _record_job_result(job: str, status: str, detail: str = "") -> None:
    """记录作业最近一次的真实结果(P14):ok / partial / failed / timeout。

    与"今天已执行"的日期标记分开:日期标记照旧写(否则失败后每 30 秒会重跑一个
    数小时的作业),但这里能看出最近一次是否成功、最近一次成功是哪天。
    夜间公告/新闻抓取另有游标续抓(services.rotating_fetch),被打断的部分下一轮会接着做。
    """
    now = datetime.now(_TZ_CN)
    _save_state(f"last_{job}_status", status)
    _save_state(f"last_{job}_status_at", now.strftime("%Y-%m-%d %H:%M"))
    _save_state(f"last_{job}_detail", _clip_detail(detail))
    if status == "ok":
        _save_state(f"last_{job}_ok_date", now.strftime("%Y-%m-%d"))


def _weekly_overdue_days(last_date: str | None, today_key: str) -> int:
    """距上次成功周度同步的天数(用于错过整个触发日后的补跑判断)。"""
    if not last_date:
        return 999
    try:
        from datetime import date as _d

        a = _d.fromisoformat(last_date)
        b = _d.fromisoformat(today_key)
        return (b - a).days
    except Exception:
        return 0


def _run_job_subprocess(job: str, timeout_sec: int) -> str:
    """在独立子进程运行调度作业，避免重任务阻塞 API 进程线程池。

    返回子进程最后一行输出(JSON 摘要)；非零退出码抛异常。
    """
    import os
    import subprocess
    import sys

    script = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "scripts",
        "run_scheduled_job.py",
    )
    # 用 Popen + 登记表(带 deadline),让看门狗线程能在 WAL 失控或作业超时时强杀。
    # start_new_session=True:子进程自成进程组,孙进程(tushare/qlib)才能被 killpg 连根拔。
    proc = subprocess.Popen(
        [sys.executable, script, job],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    with _procs_lock:
        _running_procs[proc.pid] = {
            "proc": proc, "label": job,
            "deadline": time.time() + timeout_sec, "deadline_sec": timeout_sec,
        }
    try:
        # communicate(timeout) 作首道防线;但实测它曾未能杀掉超时作业,
        # 故真正的兜底是看门狗线程按 deadline 巡检 killpg(见 _wal_watchdog_loop)。
        stdout, stderr = proc.communicate(timeout=timeout_sec)
    except subprocess.TimeoutExpired:
        _kill_proc_tree(proc, job)
        stdout, stderr = proc.communicate()
        raise RuntimeError(f"timeout after {timeout_sec}s")
    finally:
        with _procs_lock:
            _running_procs.pop(proc.pid, None)
    lines = [ln for ln in (stdout or "").strip().split("\n") if ln.strip()]
    last = lines[-1] if lines else ""
    if proc.returncode != 0:
        # 被看门狗 kill 时 returncode 为负(信号),提示 WAL 失控止损
        raise RuntimeError(f"exit={proc.returncode} stderr={(stderr or '')[-300:]}")
    return last


def start_scheduler(app):
    """在 FastAPI startup 中调用"""

    def _loop():
        # 状态持久化在 DB，进程重启后自动恢复；触发条件为
        # 「已过当日触发时刻 且 今天尚未执行」→ 错过窗口也会在重启后补跑
        state = _load_state()
        # WAL 看门狗独立跑在 _wal_watchdog_loop 线程(见 start_scheduler)。
        # 不放这里:本循环在 _run_job_subprocess 阻塞期间(可数小时)无法自查,
        # 正是上次 WAL 涨到 158GB 无人干预的根因。
        while True:
            now = datetime.now(_TZ_CN)  # A股任务按北京时间触发
            today_key = now.strftime("%Y-%m-%d")
            from config import (
                V5_NIGHTLY_FETCH_HOUR,
                V5_NIGHTLY_FETCH_MINUTE,
                V5_WEEKLY_HOUR,
                V5_WEEKLY_MINUTE,
                V5_WEEKLY_WEEKDAY,
            )

            now_minutes = now.hour * 60 + now.minute

            # 触发后先执行、执行完(含内部报错)再持久化标记：
            # 中途被 kill → 状态未写入 → 重启后自动补跑（各步骤写库均幂等）
            if (
                now_minutes >= V5_NIGHTLY_FETCH_HOUR * 60 + V5_NIGHTLY_FETCH_MINUTE
                and state.get(_STATE_KEYS["nightly_fetch"]) != today_key
            ):
                try:
                    out = _run_job_subprocess("nightly", timeout_sec=3 * 3600)
                    logger.info("[Scheduler] V5 nightly fetch(子进程): %s", out)
                    _record_job_result("nightly", _status_from_output(out), out)
                except Exception as e:
                    logger.warning("[Scheduler] V5 nightly fetch failed: %s", e)
                    _record_job_result("nightly", _status_from_error(e), str(e))
                state[_STATE_KEYS["nightly_fetch"]] = today_key
                _save_state(_STATE_KEYS["nightly_fetch"], today_key)
            if (
                (
                    # 正常:周度触发日且已过触发时刻
                    (now.weekday() == V5_WEEKLY_WEEKDAY
                     and now_minutes >= V5_WEEKLY_HOUR * 60 + V5_WEEKLY_MINUTE)
                    # 补跑:整个触发日后端离线错过时,距上次成功≥7天则任意日补跑
                    # (否则要再等一整周;日/夜间任务无此限制,周度曾因此卡9天)
                    or _weekly_overdue_days(state.get(_STATE_KEYS["weekly_sync"]), today_key) >= 7
                )
                and now_minutes >= V5_WEEKLY_HOUR * 60 + V5_WEEKLY_MINUTE
                and state.get(_STATE_KEYS["weekly_sync"]) != today_key
            ):
                try:
                    out = _run_job_subprocess("weekly", timeout_sec=6 * 3600)
                    logger.info("[Scheduler] V5 weekly sync(子进程): %s", out)
                    _record_job_result("weekly", _status_from_output(out), out)
                    # 每周同步申万行业分类
                    from services.bg_spawn import spawn_once  # 结束后回收,不留僵尸
                    spawn_once("sync_industry_batch", ["sync_industry_batch.py"])
                except Exception as e:
                    logger.warning("[Scheduler] V5 weekly sync failed: %s", e)
                    _record_job_result("weekly", _status_from_error(e), str(e))
                state[_STATE_KEYS["weekly_sync"]] = today_key
                _save_state(_STATE_KEYS["weekly_sync"], today_key)
            if (
                now.hour >= 8
                and state.get(_STATE_KEYS["technical_retry"]) != today_key
            ):
                try:
                    out = _run_job_subprocess("technical_retry", timeout_sec=3600)
                    logger.info("[Scheduler] technical no_source retry(子进程): %s", out)
                    _record_job_result("technical_retry", _status_from_output(out), out)
                except Exception as e:
                    logger.warning("[Scheduler] technical retry failed: %s", e)
                    _record_job_result("technical_retry", _status_from_error(e), str(e))
                state[_STATE_KEYS["technical_retry"]] = today_key
                _save_state(_STATE_KEYS["technical_retry"], today_key)
            if (
                now_minutes >= 9 * 60 + 35
                and state.get(_STATE_KEYS["morning_tasks"]) != today_key
            ):
                logger.info("[Scheduler] %s 触发开盘执行任务(子进程)...", datetime.now().strftime("%H:%M"))
                morning_locked = False
                try:
                    out = _run_job_subprocess("morning", timeout_sec=1800)
                    logger.info("[Scheduler] 开盘执行任务(子进程): %s", out)
                    _record_job_result("morning", _status_from_output(out), out)
                except Exception as e:
                    logger.warning("[Scheduler] run_morning_tasks failed: %s", e)
                    _record_job_result("morning", _status_from_error(e), str(e))
                    # 锁类失败=瞬态(nightly/批任务持写锁)→ 不落 done 标记,下轮(30s)重试直到锁释放。
                    # 否则一次撞锁就被标记完成、当天永不再执行——开盘建仓/调仓永久不落地的元凶。
                    morning_locked = "locked" in str(e).lower()
                if not morning_locked:
                    state[_STATE_KEYS["morning_tasks"]] = today_key
                    _save_state(_STATE_KEYS["morning_tasks"], today_key)
            if (
                now_minutes >= 15 * 60 + 30
                and state.get(_STATE_KEYS["daily_tasks"]) != today_key
            ):
                logger.info("[Scheduler] %s 触发每日任务(子进程)...", datetime.now().strftime("%H:%M"))
                try:
                    out = _run_job_subprocess("daily", timeout_sec=3 * 3600)
                    logger.info("[Scheduler] 每日任务(子进程): %s", out)
                    _record_job_result("daily", _status_from_output(out), out)
                except Exception as e:
                    logger.warning("[Scheduler] run_daily_tasks failed: %s", e)
                    _record_job_result("daily", _status_from_error(e), str(e))
                state[_STATE_KEYS["daily_tasks"]] = today_key
                _save_state(_STATE_KEYS["daily_tasks"], today_key)

            # ── 美股/ETF:按【美东时间】盘后触发(独立于 A股北京时区)──
            # 美股 16:00 ET 收盘,17:30 后 yfinance EOD 就绪;工作日触发,状态用美东日期。
            us_now = datetime.now(_TZ_US)
            us_key = us_now.strftime("%Y-%m-%d")
            if (
                us_now.weekday() < 5
                and us_now.hour * 60 + us_now.minute >= 17 * 60 + 30
                and state.get(_STATE_KEYS["us_daily"]) != us_key
            ):
                logger.info("[Scheduler] %s ET 触发美股同步(子进程)...", us_now.strftime("%H:%M"))
                try:
                    out = _run_job_subprocess("us_daily", timeout_sec=2400)
                    logger.info("[Scheduler] 美股同步(子进程): %s", out)
                    _record_job_result("us_daily", _status_from_output(out), out)
                except Exception as e:
                    logger.warning("[Scheduler] us_daily failed: %s", e)
                    _record_job_result("us_daily", _status_from_error(e), str(e))
                state[_STATE_KEYS["us_daily"]] = us_key
                _save_state(_STATE_KEYS["us_daily"], us_key)
            time.sleep(30)

    t = threading.Thread(target=_loop, daemon=True, name="daily-scheduler")
    t.start()
    wt = threading.Thread(target=_wal_watchdog_loop, daemon=True, name="wal-watchdog")
    wt.start()
    logger.info(
        "[Scheduler] 每日自动任务已启动 (9:35开盘执行, 15:30收盘入队, 状态持久化+错过窗口自动补跑); "
        "WAL看门狗已启动 (软顶%dMB TRUNCATE / 硬顶%dMB 强杀作业)",
        _WAL_SOFT_CAP_MB, _WAL_HARD_CAP_MB,
    )


def run_morning_tasks() -> str:
    """开盘执行待处理自动卖单/调仓。"""
    msg = ""
    started = datetime.now().isoformat(timespec="seconds")
    try:  # 先处理今天除权的送转 / 分红,再执行待成交单(持仓股数、现金要先对)
        from services.corporate_actions import run_morning

        ca = run_morning()
        if ca and ca != "无":
            msg += f"除权除息({ca}) "
    except Exception as e:
        msg += f"除权除息:{str(e)[:40]} "
    try:
        from services.portfolio_svc import execute_pending_orders_at_open

        r = execute_pending_orders_at_open()
        if r.get("executed"):
            msg += f"开盘执行({r['executed']}: 海龟{r.get('turtle_exits', 0)} 调仓{r.get('rebalances', 0)}) "
        elif r.get("reason"):
            msg += f"开盘执行跳过({r['reason']}) "
        else:
            msg += "开盘执行(无待办) "
        if r.get("rebalance_noop"):
            msg += f"本期无调仓{len(r['rebalance_noop'])}(策略没选出股票,如行业轮动无加仓行业) "
        if r.get("cancelled"):
            msg += f"作废孤儿卖单{len(r['cancelled'])} "
        if r.get("errors"):
            first = r["errors"][0]
            msg += f"错误{len(r['errors'])}(首个:{first.get('kind')}#{first.get('order_id')} {str(first.get('error'))[:40]}) "
    except Exception as e:
        msg += f"开盘执行:{e} "
    try:  # D5:新旧引擎并行对比(只比较,不影响成交)
        from db_util import connect_db
        from services.paper_shadow import recent

        c = connect_db(ro=True)
        try:
            sh = recent(c, started)
        finally:
            c.close()
        if sh["runs"]:
            msg += f"新旧引擎对比{sh['runs']}次" + (f",不一致{sh['different']}次 " if sh["different"] else ",全部一致 ")
    except Exception as e:
        msg += f"引擎对比:{str(e)[:40]} "
    logger.info("[Scheduler] %s", msg.strip())
    return msg


def _persist_dimension_rows(table: str, rows: list[dict], date_key: str = "date") -> int:
    """写入 capital_scores / sentiment_scores 等维度表。"""
    if not rows:
        return 0
    conn = sqlite3.connect(DB_PATH)
    count = 0
    try:
        if table == "capital_scores":
            for r in rows:
                conn.execute(
                    """INSERT OR REPLACE INTO capital_scores
                    (stock_id, date, composite_score, flow_score, turnover_score,
                     volume_score, change_score, holder_score, breakdown_json)
                    VALUES (?,?,?,?,?,?,?,?,?)""",
                    (
                        r["stock_id"],
                        r.get(date_key, r.get("date")),
                        r.get("composite_score", r.get("score", 0)),
                        r.get("flow_score", 0),
                        r.get("turn_score", r.get("turnover_score", 0)),
                        r.get("volume_score", 0),
                        r.get("change_score", 0),
                        r.get("holder_score", 0),
                        r.get("breakdown_json", "{}"),
                    ),
                )
                count += 1
        elif table == "sentiment_scores":
            for r in rows:
                conn.execute(
                    """INSERT OR REPLACE INTO sentiment_scores
                    (stock_id, date, composite_score, breakdown_json)
                    VALUES (?,?,?,?)""",
                    (
                        r["stock_id"],
                        r.get(date_key, r.get("date")),
                        r.get("score", r.get("composite_score", 0)),
                        r.get("breakdown_json", "{}"),
                    ),
                )
                count += 1
        conn.commit()
    finally:
        conn.close()
    return count


def _sync_to_comprehensive(table: str, column: str, calc_date: str) -> int:
    from services.comprehensive_store import upsert_dimension_score

    conn = sqlite3.connect(DB_PATH)
    synced = 0
    try:
        rows = conn.execute(
            f"SELECT stock_id, composite_score FROM [{table}] WHERE date=? AND composite_score IS NOT NULL",
            (calc_date,),
        ).fetchall()
    finally:
        conn.close()
    for stock_id, score in rows:
        upsert_dimension_score(int(stock_id), column, float(score), calc_date=calc_date)
        synced += 1
    return synced


def _todays_quotes_ready() -> bool:
    """今天(若为交易日)的行情是否已入库。非交易日恒为True。"""
    import sqlite3
    from datetime import date as dt_date

    today_str = dt_date.today().strftime("%Y-%m-%d")
    conn = sqlite3.connect(DB_PATH, timeout=30)
    try:
        cal = conn.execute(
            "SELECT is_open FROM trade_calendar WHERE cal_date=?", (today_str,)
        ).fetchone()
        if cal is not None and not cal[0]:
            return True  # 非交易日
        n = conn.execute(
            "SELECT COUNT(*) FROM stock_daily_quotes WHERE trade_date=?", (today_str,)
        ).fetchone()[0]
        return n > 1000
    except sqlite3.OperationalError:
        return True  # 表缺失等异常时不阻塞流程
    finally:
        conn.close()


def _arctic_daily_sync(timeout: int = 600) -> str:
    """D7 双写:把最近缺的 Tushare 日线追加进 ArcticDB(scripts/arctic_daily_sync.py,子进程)。
    返回简短摘要;没有 ArcticDB 库目录时脚本自己跳过。非 0 退出抛异常。"""
    import json
    import os
    import subprocess
    import sys

    script = os.path.join(os.path.dirname(os.path.dirname(__file__)), "scripts", "arctic_daily_sync.py")
    r = subprocess.run([sys.executable, script], capture_output=True, text=True, timeout=timeout)
    lines = [ln for ln in (r.stdout or "").splitlines() if ln.strip()]
    if r.returncode != 0:
        raise RuntimeError(f"exit={r.returncode} {(r.stderr or '')[-120:]}")
    try:
        s = json.loads(lines[-1])
    except Exception:
        return (lines[-1] if lines else "")[:80]
    if "skipped" in s:
        return "跳过:没有库"
    short = {k: len(v) for k, v in (s.get("short") or {}).items()}
    return f"至{(s.get('last') or {}).get('daily')}" + (f",没发全{short}" if short else "")


def _arctic_factor_daily(timeout: int = 600) -> str:
    """D7 第 2 批:把技术因子续进 ArcticDB factor_tech(scripts/arctic_factor_daily.py,子进程)。
    factor_tech 还没回算时脚本自己跳过。非 0 退出抛异常。"""
    import json
    import os
    import subprocess
    import sys

    script = os.path.join(os.path.dirname(os.path.dirname(__file__)), "scripts", "arctic_factor_daily.py")
    r = subprocess.run([sys.executable, script], capture_output=True, text=True, timeout=timeout)
    lines = [ln for ln in (r.stdout or "").splitlines() if ln.strip()]
    if r.returncode != 0:
        raise RuntimeError(f"exit={r.returncode} {(r.stderr or '')[-120:]}")
    try:
        s = json.loads(lines[-1])
    except Exception:
        return (lines[-1] if lines else "")[:80]
    if "skipped" in s:
        return "跳过:" + str(s["skipped"])[:30]
    return f"至{s.get('daily_last')},追加{s.get('appended_days', 0)}天"


def _risk_model_daily(timeout: int = 600) -> str:
    """D14:重算风险模型文件 data/cache/risk_model(scripts/risk_model.py,子进程;只读 ArcticDB,不写库)。非 0 退出抛异常。"""
    import json
    import subprocess
    import sys

    script = os.path.join(os.path.dirname(os.path.dirname(__file__)), "scripts", "risk_model.py")
    r = subprocess.run([sys.executable, script], capture_output=True, text=True, timeout=timeout)
    if r.returncode != 0:
        raise RuntimeError(f"exit={r.returncode} {(r.stderr or '')[-120:]}")
    s = json.loads([ln for ln in r.stdout.splitlines() if ln.strip()][-1])
    return f"至{s['end']},{s['seconds']}秒"


def _quality_factor_daily(timeout: int = 600) -> str:
    """质量合成因子 F032:最近 5 个交易日里缺的补上(scripts/quality_factor_daily.py,子进程)。当天没算出来抛异常。"""
    import json
    import subprocess
    import sys

    script = os.path.join(os.path.dirname(os.path.dirname(__file__)), "scripts", "quality_factor_daily.py")
    r = subprocess.run([sys.executable, script, "--write"], capture_output=True, text=True, timeout=timeout)
    if r.returncode != 0:
        raise RuntimeError(f"exit={r.returncode} {(r.stderr or '')[-120:]}")
    s = json.loads([ln for ln in r.stdout.splitlines() if ln.strip()][-1])
    return f"补{s.get('days', 0)}天/{s.get('rows', 0)}行"


def _valuation_snapshot_retry(min_rows: int = 1000, timeout: int = 300) -> str:
    """最新完整交易日的估值快照不到 min_rows 行时,只跑 tushare_bulk_backfill 的估值一步(1–2 次请求)。
    够了返回空串;补拉后返回"N 行"。

    明确拉"库里最新完整交易日"那天:每日任务里(北京 15:50 前后)daily_basic 可能还没发布(12/9 补拉后仍 0 行),
    夜间任务(北京 02:00)会再调一次,那时 Tushare 日历上的最近交易日已是当天,不指定日期会拉错天。"""
    import json as _json
    import os
    import subprocess
    import sys

    from config import latest_trading_date
    from db_util import connect_db

    day = latest_trading_date()
    c = connect_db(ro=True)
    try:
        n = c.execute("SELECT COUNT(*) FROM valuation_snapshots WHERE as_of_date=?", (day,)).fetchone()[0]
    finally:
        c.close()
    if n >= min_rows:
        return ""
    script = os.path.join(os.path.dirname(os.path.dirname(__file__)), "scripts", "tushare_bulk_backfill.py")
    r = subprocess.run([sys.executable, script, "--skip-quotes", "--skip-financials", "--skip-fund-flow",
                        "--skip-suspend", "--skip-sector-flow", "--valuation-date", day],
                       capture_output=True, text=True, timeout=timeout)
    if r.returncode != 0:
        raise RuntimeError(f"exit={r.returncode} {(r.stderr or '')[-120:]}")
    last = (r.stdout or "").strip().splitlines()[-1] if (r.stdout or "").strip() else ""
    try:
        rows = _json.loads(last.replace("'", '"'))["valuation"]["rows"]
    except Exception:
        rows = "?"
    return f"{day} 原 {n} 行 → {rows} 行"


FAILED_STEPS_MARK = "⚠️失败步骤("
DAILY_PARTIAL_MARKERS = ("行情tushare失败", "当日行情不全", FAILED_STEPS_MARK)


def daily_ok(msg: str) -> bool:
    """每日任务摘要 → 是否完整成功。行情步失败、当天行情不全、或任何一步报错都记 partial。"""
    return not any(m in (msg or "") for m in DAILY_PARTIAL_MARKERS)


def _quotes_incomplete(target: str, today=None) -> int | None:
    """今天是交易日、但最近一个行情完整的交易日(target)不是今天 → 返回今天已入库的行数;否则 None。"""
    import sqlite3
    from datetime import date as dt_date

    from services.trade_calendar import is_trading_day

    today = today or dt_date.today()
    if target >= today.isoformat() or not is_trading_day(today):
        return None
    conn = sqlite3.connect(DB_PATH, timeout=30)
    try:
        return conn.execute(
            "SELECT COUNT(*) FROM stock_daily_quotes WHERE trade_date=?", (today.isoformat(),)
        ).fetchone()[0]
    finally:
        conn.close()


def _scores_missing(day: str, limit: float = 0.5) -> str | None:
    """当天的评分残缺 → 一句说明;够用 → None。残缺时选股会退回上一个完整的评分日(20261222),这里让它当天就被看到。"""
    from db_util import connect_db

    conn = connect_db(ro=True)
    try:
        n, empty = conn.execute(
            "SELECT COUNT(*), COALESCE(SUM(composite_v5 IS NULL), 0) FROM comprehensive_scores WHERE calc_date=?", (day,)
        ).fetchone()
    finally:
        conn.close()
    if n == 0:
        return f"{day} 一行评分都没有"
    return f"{day} 有 {empty}/{n} 只没有 V5 综合分" if empty / n > limit else None


def _open_daily_log():
    """分步日志落盘 → 子进程被 kill/超时后仍能看到卡在哪一步(stdout 被 capture 吞掉)。"""
    from datetime import date as dt_date

    try:
        log_dir = os.path.join(DATA_DIR, "logs")
        os.makedirs(log_dir, exist_ok=True)
        path = os.path.join(log_dir, f"daily_{dt_date.today():%Y%m%d}.log")
        fh = open(path, "a", encoding="utf-8")
        return fh
    except Exception as e:
        logger.warning("[Scheduler] 打开 daily 日志失败: %s", e)
        return None


def _dlog(fh, text: str) -> None:
    """写一行带时间戳的分步日志并立即 flush(卡死时最后一行=正卡住的步)。"""
    if fh is None:
        return
    try:
        fh.write(f"{datetime.now():%H:%M:%S} WAL={_wal_mb():.0f}MB  {text}\n")
        fh.flush()
    except Exception:
        pass


def _bound_wal(fh=None) -> None:
    """重写入步骤之间主动 TRUNCATE,不让 WAL 在一次 daily 里堆到失控(治本,配合看门狗兜底)。"""
    try:
        import database as _db

        r = _db.checkpoint("TRUNCATE", wal_threshold_mb=0)
        _dlog(fh, f"· WAL自限 {r.get('result')}")
    except Exception as e:
        _dlog(fh, f"· WAL自限失败 {e}")


def run_daily_tasks():
    from datetime import date as dt_date

    msg = ""
    _fh = _open_daily_log()
    failed: list[str] = []

    def _fail(step: str, err) -> None:
        """记下报错的步骤:写进分步日志,最后汇总到摘要开头(状态记 partial)。以前只有行情步失败才算。"""
        failed.append(step)
        _dlog(_fh, f"✗ {step} 失败: {str(err)[:300]}")

    _dlog(_fh, "════ run_daily_tasks 开始 ════")

    # ① 批量日行情同步 — 主源 Tushare（按日批量，快且不受 eastmoney 封锁影响）
    #    15:30 紧贴收盘,Tushare 当日日线可能尚未发布：未就绪则等待重试(最多4次×15分钟)
    #    失败时回退 tencent/eastmoney 逐股路径
    try:
        import subprocess, sys, os
        scripts_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), "scripts")
        for attempt in range(1, 5):
            _dlog(_fh, f"▶ ①行情同步[tushare] 第{attempt}次")
            try:
                result = subprocess.run(
                    [sys.executable, "-u", os.path.join(scripts_dir, "tushare_bulk_backfill.py"),
                     "--quotes-days", "3", "--skip-financials", "--fund-flow-days", "3"],
                    capture_output=True, text=True, timeout=1200,
                )
            except subprocess.TimeoutExpired as te:
                # 子进程被 kill 后 stdout 会被吞掉:把已输出的末几行落到分步日志,才看得出卡在哪
                out = te.stdout or b""
                out = out.decode("utf-8", "replace") if isinstance(out, bytes) else out
                tail = " | ".join(out.strip().splitlines()[-3:])
                _dlog(_fh, f"· tushare 超时 {te.timeout}s,最后输出: {tail[-300:]}")
                raise RuntimeError(f"tushare 超时{te.timeout:.0f}s 最后输出:{tail[-60:]}") from te
            if result.returncode != 0:
                raise RuntimeError(f"tushare exit={result.returncode} {(result.stderr or '')[-120:]}")
            if _todays_quotes_ready():
                break
            if attempt < 4:
                msg += f"当日行情未发布(第{attempt}次),15分钟后重试 "
                _dlog(_fh, f"· 当日行情未发布,sleep 900s 后重试")
                time.sleep(900)
        last_line = (result.stdout or "").strip().split("\n")[-1]
        msg += f"行情同步[tushare]({last_line[:80]}) "
        _bound_wal(_fh)
    except Exception as e:
        _fail("行情tushare", e)
        msg += f"行情tushare失败:{str(e)[:80]} "
        try:
            result = subprocess.run(
                [sys.executable, os.path.join(scripts_dir, "sync_quotes_batch.py"),
                 "--days", "5", "--workers", "12"],
                capture_output=True, text=True, timeout=900,
            )
            last_line = (result.stdout or "").strip().split("\n")[-1]
            msg += f"行情同步[fallback]({last_line[:60]}) "
        except Exception as e2:
            _fail("行情fallback", e2)
            msg += f"行情fallback:{str(e2)[:60]} "

    # ② 市场页特色数据：沪深股通十大成交 / L2 资金流 / 资金共振 / 市场广度·总貌
    try:
        import subprocess, sys, os

        scripts_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), "scripts")
        for script, label, extra_args, timeout in [
            ("tushare_sync_hsgt_top10.py", "沪深股通", ["--days", "5"], 600),
            ("tushare_sync_moneyflow_detail.py", "L2资金流", ["--days", "5"], 1200),
            ("compute_alpha_factors_v1.py", "资金共振", ["--days", "5", "--skip-surprise"], 900),
            ("akshare_sync_market_breadth.py", "市场广度", [], 300),
            ("tushare_sync_etf.py", "ETF", ["--quotes-days", "3", "--flow-days", "3"], 600),
            # 波动率温度(D28 第 4 条):上交所 ETF 期权日线 + 隐含波动率;当天期权日线可能还没发布,5 天窗口次日补
            ("tushare_sync_options.py", "期权波动率", ["--days", "5"], 600),
            # 美股/ETF 已拆到「us_daily」按美东时间盘后触发,不再挂在 A股 daily 里。
        ]:
            try:
                _dlog(_fh, f"▶ ②{label}")
                r = subprocess.run(
                    [sys.executable, os.path.join(scripts_dir, script)] + extra_args,
                    capture_output=True,
                    text=True,
                    timeout=timeout,
                )
                tail = (r.stdout or "").strip().split("\n")[-1][:50]
                if r.returncode == 0:
                    msg += f"{label}({tail}) "
                else:
                    _fail(label, (r.stderr or tail)[-300:])
                    msg += f"{label}失败({(r.stderr or tail)[-40:]}) "
            except Exception as e:
                _fail(label, e)
                msg += f"{label}:{str(e)[:40]} "
        _bound_wal(_fh)
    except Exception as e:
        _fail("市场特色", e)
        msg += f"市场特色:{e} "

    # 同花顺当日强势股归因(市场页热点)。此前从未接入调度→ths_hotspots 停更数月。
    try:
        _dlog(_fh, "▶ 同花顺热点")
        from services.astock_data import sync_ths_hotspots

        r = sync_ths_hotspots()
        if r.get("error"):
            _fail("同花顺热点", r["error"])
        msg += f"同花顺热点({r.get('error') or r.get('count', 0)}) "
    except Exception as e:
        _fail("同花顺热点", e)
        msg += f"同花顺热点:{str(e)[:40]} "

    # 龙虎榜:以前只有周度任务拉,周中评分最多少 5 个交易日。当天的榜常在晚上才出,往回看 5 天,漏的次日补上
    try:
        _dlog(_fh, "▶ 龙虎榜")
        from services.lhb_sync import sync_lhb_recent_days

        r = sync_lhb_recent_days(days=5)
        msg += f"龙虎榜({r.get('days_with_data', 0)}/{r.get('days_scanned', 0)}天,{r.get('rows_written', 0)}行) "
    except Exception as e:
        _fail("龙虎榜", e)
        msg += f"龙虎榜:{str(e)[:40]} "

    # 目标日期必须在行情同步之后解析，否则全流程按旧交易日计算。
    # latest_trading_date 只认行情完整的日子:当天行情不全时下游退回上一个完整交易日,
    # 当天也不入队新单(上一交易日的单已在它自己的每日任务里入过队),状态记 partial。
    today = latest_trading_date()
    try:
        today_n = _quotes_incomplete(today)
    except Exception as e:  # 查不了就按原流程走,不让整个每日任务挂掉
        today_n = None
        _dlog(_fh, f"· 行情完整性检查失败 {e}")
    warn = f"⚠️当日行情不全({today_n}行),按上一完整交易日计算,不入队新单 " if today_n is not None else ""
    if warn:
        _dlog(_fh, f"· {warn}")
    msg = f"{dt_date.today()}→{today} 自动任务: " + warn + msg

    try:
        _dlog(_fh, "▶ ArcticDB日线")
        r = _arctic_daily_sync()
        _dlog(_fh, f"· {r}")
        msg += f"ArcticDB日线({r}) "
    except Exception as e:  # 只多写一份 ArcticDB,失败不影响后面的步骤
        _fail("ArcticDB日线", e)
        msg += f"ArcticDB日线:{str(e)[:60]} "

    try:
        _dlog(_fh, "▶ ArcticDB技术因子")
        r = _arctic_factor_daily()
        _dlog(_fh, f"· {r}")
        msg += f"ArcticDB技术因子({r}) "
    except Exception as e:  # 只多写一份 ArcticDB,失败不影响后面的步骤
        _fail("ArcticDB技术因子", e)
        msg += f"ArcticDB技术因子:{str(e)[:60]} "

    try:  # 行情同步那一刻 daily_basic 可能还没发布(12/7 拉到 0 行):这时日线双写已过,再补拉一次估值快照
        r = _valuation_snapshot_retry()
        if r:
            _dlog(_fh, f"· 估值快照补拉 {r}")
            msg += f"估值快照补拉({r}) "
    except Exception as e:
        _fail("估值快照补拉", e)
        msg += f"估值快照补拉:{str(e)[:60]} "

    try:
        _dlog(_fh, "▶ 估值")
        from services.valuation_engine import compute_valuation_scores

        r = compute_valuation_scores()
        msg += f"估值({r.get('computed', 0)}) "
    except Exception as e:
        _fail("估值", e)
        msg += f"估值:{e} "

    try:
        _dlog(_fh, "▶ 基本面基准")
        from services.factor_percentile_cache import refresh_daily_baseline

        r = refresh_daily_baseline()
        msg += f"基本面基准({r.get('stock_count', 0)}) "
    except Exception as e:
        _fail("基本面基准", e)
        msg += f"基本面基准:{e} "

    try:  # 每周第一个交易日全市场重算一次(7/12 起丢了这一步,评分停在年中);放在因子之前,F002 当天就用新分
        _dlog(_fh, "▶ 基本面周算")
        from services.factor_scores_weekly import refresh_if_due

        r = refresh_if_due(today, quotes_ok=today_n is None)
        _dlog(_fh, f"· {r or '本周已算或非交易日'}")
        if r:
            msg += f"基本面周算({r}) "
        _bound_wal(_fh)
    except Exception as e:
        _fail("基本面周算", e)
        msg += f"基本面周算:{str(e)[:80]} "

    try:
        _dlog(_fh, "▶ 技术面")
        from services.batch_score_compute import _active_ids, compute_technical

        r = compute_technical(_active_ids(None), today)
        msg += f"技术面(filled={r.get('filled', 0)},cache={r.get('from_cache', 0)}) "
        _bound_wal(_fh)
    except Exception as e:
        _fail("技术面", e)
        msg += f"技术面:{e} "

    try:
        import sqlite3

        from config import DB_PATH

        has_log = False
        try:
            conn = sqlite3.connect(DB_PATH)
            row = conn.execute(
                "SELECT 1 FROM factor_compute_log LIMIT 1"
            ).fetchone()
            has_log = row is not None
            conn.close()
        except sqlite3.OperationalError:
            has_log = False

        _dlog(_fh, "▶ 因子")
        if has_log:
            from services.factor_incremental import compute_factors_incremental

            r = compute_factors_incremental()
            msg += f"因子增量({r.get('cells_written', 0)}{',factor_tech' if r.get('tech_source') == 'factor_tech' else ''}) "
        else:
            from services.factor_factory import compute_factors

            r = compute_factors()
            msg += f"因子全量({r.get('factors_computed', 0)}) "
        _bound_wal(_fh)
    except Exception as e:
        _fail("因子", e)
        msg += f"因子:{e} "

    try:
        _dlog(_fh, "▶ 因子历史")
        from services.factor_history_expand import expand_factor_history

        r = expand_factor_history(days=90)
        msg += (
            f"因子历史({r.get('factor_history_days', 0)}天,"
            f"算{r.get('computed_days', '?')}/跳{r.get('skipped_days', '?')}) "
        )
    except Exception as e:
        _fail("因子历史", e)
        msg += f"因子历史:{e} "

    try:
        _dlog(_fh, "▶ 质量因子")
        r = _quality_factor_daily()
        _dlog(_fh, f"· {r}")
        msg += f"质量因子({r}) "
    except Exception as e:  # 只供展示和评估,失败不影响评分、调仓
        _fail("质量因子", e)
        msg += f"质量因子:{str(e)[:60]} "

    try:
        _dlog(_fh, "▶ 因子保留")
        from services.factor_retention import prune_empty_factors, prune_factor_values

        r = prune_factor_values()
        if r.get("pruned"):
            msg += f"因子保留(清{r.get('days_removed')}天/{r['pruned']}行) "
        e0 = prune_empty_factors()
        if e0.get("removed"):
            msg += f"空壳清理({e0['removed']}) "
    except Exception as e:
        _fail("因子保留", e)
        msg += f"因子保留:{e} "

    try:
        _dlog(_fh, "▶ 利息保障")
        from services.financial_backfill import backfill_interest_coverage

        r = backfill_interest_coverage()
        msg += f"利息保障({r.get('updated', 0)}) "
    except Exception as e:
        _fail("利息保障", e)
        msg += f"利息保障:{e} "

    # 因子合成预设(tech_multi_*)不再每晚跑(Harry 12/9 定):没有组合用它,门槛判定近乎随机导致时有时无,
    # 还白算 4 次 IC 分析。要用时在因子页手动触发;手动合成 / 因子组合 / GP / 表达式不受影响。

    try:
        _dlog(_fh, "▶ 评分历史")
        from services.score_history_expand import expand_score_history

        r = expand_score_history(days=90)
        msg += (
            f"评分历史({r.get('score_history_days', 0)}天,"
            f"算{r.get('computed_days', '?')}/跳{r.get('skipped_days', '?')}) "
        )
    except Exception as e:
        _fail("评分历史", e)
        msg += f"评分历史:{e} "

    try:
        _dlog(_fh, "▶ 主力流")
        from services.fund_flow_sync import sync_stock_fund_flow

        ff = sync_stock_fund_flow()
        msg += f"主力流({ff.get('synced', 0)}) "
    except Exception as e:
        _fail("主力流", e)
        msg += f"主力流:{e} "

    try:
        _dlog(_fh, "▶ 资金")
        from services.capital_scorer import compute_all_capital

        results = compute_all_capital(today)
        n = _persist_dimension_rows("capital_scores", results)
        synced = _sync_to_comprehensive("capital_scores", "capital_score", today)
        msg += f"资金({n},同步{synced}) "
        _bound_wal(_fh)
    except Exception as e:
        _fail("资金", e)
        msg += f"资金:{e} "

    try:
        _dlog(_fh, "▶ 情绪")
        from services.sentiment_scorer import compute_all_sentiment

        results = compute_all_sentiment(today)
        n = _persist_dimension_rows("sentiment_scores", results)
        synced = _sync_to_comprehensive("sentiment_scores", "mood_score", today)
        msg += f"情绪({n},同步{synced}) "
        _bound_wal(_fh)
    except Exception as e:
        _fail("情绪", e)
        msg += f"情绪:{e} "

    try:
        _dlog(_fh, "▶ 政策同步")
        synced = _sync_to_comprehensive("policy_scores", "policy_score", today)
        msg += f"政策同步({synced}) "
    except Exception as e:
        _fail("政策同步", e)
        msg += f"政策同步:{e} "

    try:
        _dlog(_fh, "▶ ML训练")
        from config import ML_DAILY_TRAIN

        if not ML_DAILY_TRAIN:
            # 默认跳过:预测消费长期 force-off,每天训练只会跑到 900s 超时白耗(见 config)
            msg += "ML训练:跳过(AFR_ML_DAILY_TRAIN=false) "
        else:
            from services.ml_predictions import run_qlib_train_job, sync_ml_to_comprehensive

            tr = run_qlib_train_job({"train_days": 120})
            if tr.get("status") == "done":
                sy = sync_ml_to_comprehensive()
                n_models = len(tr.get("models") or [])
                msg += f"ML(h{tr.get('horizons',[])},{n_models}模型,{sy.get('updated', 0)}股) "
            else:
                msg += f"ML:{tr.get('reason', tr.get('status'))} "
    except Exception as e:
        _fail("ML", e)
        msg += f"ML:{e} "

    # 原"DB快照"(每天把主库整库复制成 afr_read.db)已停用(P4):读取方改读主库

    try:
        _dlog(_fh, "▶ 备份")
        import database as db

        db.backup()
        msg += "备份OK "
    except Exception as e:
        _fail("备份", e)
        msg += f"备份失败:{e} "

    try:
        _dlog(_fh, "▶ V5日常")
        from services.v5_data_sync import sync_v5_daily

        v5 = sync_v5_daily()
        cov = v5.get("news_event_coverage") or {}
        msg += (
            f"V5日常({cov.get('coverage_pct', '?')}%,"
            f"{'OK' if v5.get('ok') else '部分'}) "
        )
    except Exception as e:
        _fail("V5日常", e)
        msg += f"V5日常:{e} "

    try:
        _dlog(_fh, "▶ 宏观")
        from services.macro_sync import sync_macro_indicators

        sync_macro_indicators()
        msg += "宏观OK "
    except Exception as e:
        _fail("宏观", e)
        msg += f"宏观:{e} "

    try:
        _dlog(_fh, "▶ 事件日历")
        from services.event_calendar import run_daily as _ev_daily

        _ev = _ev_daily()
        _dlog(_fh, f"· {_ev}")
        msg += f"事件日历({_ev}) "
    except Exception as e:
        _fail("事件日历", e)
        msg += f"事件日历:{str(e)[:60]} "

    try:
        from services.batch_score_guard import can_run_sync
        from services.comprehensive import sync_all_dimensions
        from services.score_gap_scanner import scan_gaps

        _dlog(_fh, "▶ 维度同步")
        ok, reason = can_run_sync()
        if not ok:
            logger.info("[Scheduler] skip sync_all_dimensions: %s", reason)
            msg += f"维度同步跳过({reason}) "
        else:
            gaps = scan_gaps(target_date=today)
            if gaps.get("missing_total", 0) > 0 or gaps.get("stale_total", 0) > 0:
                sync_result = sync_all_dimensions(
                    stock_ids=None,
                    calc_date=today,
                    overwrite=False,
                    refresh_stale=True,
                )
                msg += f"维度同步({sync_result.get('affected_stocks', 0)}股) "
            else:
                msg += "维度同步(无缺口) "
        _bound_wal(_fh)
    except Exception as e:
        _fail("维度同步", e)
        msg += f"维度同步:{e} "

    try:
        bad = _scores_missing(today)
        if bad:
            _fail("V5评分残缺", bad)
            msg += f"⚠️V5评分残缺({bad},选股会用上一个完整的评分日) "
    except Exception as e:
        _fail("评分检查", e)
        msg += f"评分检查:{str(e)[:60]} "

    try:
        _dlog(_fh, "▶ 除权除息")
        from services.corporate_actions import run_daily as _ca_daily

        _ca = _ca_daily(today)
        _dlog(_fh, f"· {_ca}")
        msg += f"除权除息({_ca}) "
    except Exception as e:  # 失败只记摘要,不影响模拟盘快照 / 入队
        _fail("除权除息", e)
        msg += f"除权除息:{str(e)[:60]} "

    try:
        _dlog(_fh, "▶ 模拟盘快照/入队")
        from services.portfolio_svc import (
            queue_momentum_crashes,
            queue_scheduled_rebalances,
            queue_turtle_entries,
            queue_turtle_exits,
            snapshot_all_portfolios,
            stale_pending_orders,
        )

        r = snapshot_all_portfolios()
        msg += f"模拟盘快照({r.get('updated', 0)}) "
        if today_n is None:
            te = queue_turtle_exits()
            if te.get("queued"):
                msg += f"海龟出场入队({te['queued']}→{te.get('execute_date')}) "
            tn = queue_turtle_entries()
            if tn.get("queued"):
                msg += f"海龟入场入队({tn['queued']}→{tn.get('execute_date')}) "
            mc = queue_momentum_crashes()
            if mc.get("queued"):
                msg += f"动量崩溃入队({mc['queued']}→{mc.get('execute_date')}) "
            rb = queue_scheduled_rebalances()
            if rb.get("queued"):
                msg += f"调仓入队({rb['queued']}→{rb.get('execute_date')}) "
        # 积压哨兵:调仓单超期未执行 → 显形告警(时区/锁/选股静默故障的兜底探针)
        st = stale_pending_orders(max_age_days=3)
        if st["stale_count"]:
            names = ",".join(sorted({str(o["name"])[:6] for o in st["orders"]}))
            msg += f"⚠️模拟盘积压({st['stale_count']}笔>{st['max_age_days']}天:{names}) "
            logger.warning("[模拟盘哨兵] %d 笔调仓超期未执行: %s", st["stale_count"], names)
    except Exception as e:
        _fail("模拟盘", e)
        msg += f"模拟盘:{e} "

    try:
        _dlog(_fh, "▶ 风险模型")
        r = _risk_model_daily()
        _dlog(_fh, f"· {r}")
        msg += f"风险模型({r}) "
    except Exception as e:  # 只影响组合页的归因,不影响别的
        _fail("风险模型", e)
        msg += f"风险模型:{str(e)[:60]} "

    try:
        _dlog(_fh, "▶ 因子分析预热")
        from services.factor_analysis_cache import warm_all

        r = warm_all(forward_days=20)
        msg += f"因子分析预热({r.get('warmed', 0)}/{r.get('total', 0)}) "
    except Exception as e:
        _fail("因子分析预热", e)
        msg += f"因子分析预热:{e} "

    if failed:  # 放在摘要开头,状态和检查脚本一眼能看到
        msg = msg.replace("自动任务: ", f"自动任务: {FAILED_STEPS_MARK}{len(failed)}):{'、'.join(failed)} ", 1)
    _dlog(_fh, f"════ run_daily_tasks 结束 ════\n{msg}")
    if _fh is not None:
        try:
            _fh.close()
        except Exception:
            pass
    logger.info("[Scheduler] %s", msg)
    return msg
