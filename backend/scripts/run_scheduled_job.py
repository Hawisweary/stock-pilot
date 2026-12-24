"""调度作业子进程入口 — 重任务在独立进程运行，不占用 API 进程线程池。

用法: python scripts/run_scheduled_job.py {nightly|weekly|daily|technical_retry|policy_scan|...}
最后一行输出 JSON 结果，供调度器捕获记录。
"""
import argparse
import json
import logging
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

logging.basicConfig(level=logging.INFO)


def _run_script_subprocess(script_name: str, args: list[str], timeout_sec: int = 1800) -> str:
    """运行 backend/scripts 目录下的脚本，返回最后一行输出。"""
    import os
    import subprocess
    import sys

    script = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "scripts",
        script_name,
    )
    r = subprocess.run(
        [sys.executable, script] + args,
        capture_output=True,
        text=True,
        timeout=timeout_sec,
    )
    lines = [ln for ln in (r.stdout or "").strip().split("\n") if ln.strip()]
    last = lines[-1] if lines else ""
    if r.returncode != 0:
        raise RuntimeError(f"exit={r.returncode} stderr={(r.stderr or '')[-300:]}")
    return last


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("job", choices=["nightly", "weekly", "daily", "morning", "technical_retry", "warm_cache", "warm_decay", "warm_ic_review", "regime_l2_l3", "us_daily", "policy_scan"])
    parser.add_argument("--factor", default=None, help="warm_decay: 因子ID")
    parser.add_argument("--fd", type=int, default=20, help="warm_decay: 未来收益天数")
    args = parser.parse_args()

    # 跨进程互斥：同类作业全系统只允许一个实例（防调度误触发/保活风暴导致重复发射）
    import fcntl

    lock_path = f"/tmp/afr_job_{args.job}.lock"
    lock_file = open(lock_path, "w")
    try:
        fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print(json.dumps({"job": args.job, "ok": False, "summary": "已有同类作业在运行,本次跳过"}, ensure_ascii=False))
        return 0

    ok = True
    if args.job == "nightly":
        import time

        from services.job_log import JobLog
        from services.v5_data_sync import sync_v5_nightly_fetch

        # 分步日志(P14):子进程输出会被调度器捕获,被强杀后只有这个文件能看出卡在哪一步
        log = JobLog("nightly")
        t_all = time.time()
        log("════ nightly 开始 ════")
        r = sync_v5_nightly_fetch(log=log)
        steps = r.get("steps") or {}
        errs = {k: str(v.get("error"))[:80] for k, v in steps.items() if isinstance(v, dict) and v.get("error")}
        ok = not errs
        summary = f"ok={ok} errors={errs or '无'} coverage={r.get('news_event_coverage')}"

        # 日频 Tushare 数据：新股发现 + L2 资金流明细 + 沪深股通十大成交
        for script_name, label, extra_args in [
            ("tushare_sync_new_shares.py", "new_shares", ["--days", "90"]),
            ("tushare_sync_moneyflow_detail.py", "moneyflow", ["--days", "10"]),
            ("tushare_sync_hsgt_top10.py", "hsgt_top10", ["--days", "10"]),
        ]:
            script_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), script_name)
            if not os.path.isfile(script_path):
                # 例:tushare_sync_new_shares.py 未入库,主机上没有。原来夜间从没跑到这里,不曾暴露
                summary += f" {label}=跳过(脚本不存在)"
                log(f"· {label} 跳过:{script_name} 不存在")
                continue
            log(f"▶ {label} 开始")
            t0 = time.time()
            try:
                last = _run_script_subprocess(script_name, extra_args, timeout_sec=1800)
                summary += f" {label}={last[:60]}"
                log(f"✓ {label} {time.time() - t0:.0f}s {last[:120]}")
            except Exception as e:
                ok = False
                summary += f" {label}_err:{str(e)[:40]}"
                log(f"✗ {label} {time.time() - t0:.0f}s 失败: {str(e)[:200]}")
        try:  # 每日任务那次补拉时 daily_basic 可能还没发布(12/9 补拉后仍 0 行):夜里再查一次前一交易日的估值快照
            from services.scheduler import _valuation_snapshot_retry

            vr = _valuation_snapshot_retry()
            log(f"· 估值快照补拉 {vr or '已齐,不用补'}")
            if vr:
                summary += f" 估值快照补拉({vr})"
        except Exception as e:  # noqa: BLE001  补不上不影响夜间任务其他步骤
            summary += f" 估值快照补拉_err:{str(e)[:40]}"
            log(f"✗ 估值快照补拉 失败: {str(e)[:200]}")
        log(f"════ nightly 结束 {time.time() - t_all:.0f}s ok={ok} ════")
        log.close()
    elif args.job == "policy_scan":
        # 全局政策快照(DeepSeek),默认不在夜间跑(config.NIGHTLY_GLOBAL_POLICY_SCAN),需要时手动执行
        from services.policy_global import global_policy_scan

        summary = str(global_policy_scan())[:300]
    elif args.job == "weekly":
        import time

        import config
        from services.job_log import JobLog
        from services.v5_data_sync import _StepRunner, sync_v5_weekly

        # 分步日志 + 调整顺序(P15):周度任务长期跑满 6 小时被强杀,原来排在最后的日志清理和
        # 周频 Tushare 脚本从没跑到。现在先跑这些轻量步骤,再跑慢的 V5 主流程(逐股循环在最后)。
        log = JobLog("weekly")
        t_all = time.time()
        log("════ weekly 开始 ════")
        pre: dict = {"steps": {}}
        step = _StepRunner(pre, log)

        def _prune():
            from database import prune_cache_logs

            return str(prune_cache_logs(90))  # 日志保留期 90 天(P4)

        step("prune_logs", _prune)

        # 周频 Tushare 数据:业绩预告/快报 + 财报披露计划;美股 ETF profile(持仓/费率/类别/板块,变动慢)
        weekly_scripts = [
            ("tushare_sync_earnings_alerts.py", "earnings_alerts", ["--years", "1"]),
            ("tushare_sync_disclosure_dates.py", "disclosure_dates", []),
            ("us_etf_sync.py", "us_etf_profile", ["--profiles-only"]),
            # 财报:重新下载最近 4 个报告期 → ArcticDB → 评分用的两张表。要在 V5 主流程之前
            ("fin_sync.py", "fin_sync", ["--weekly"]),
            # 因子拥挤度(D13):只读 ArcticDB,写 data/cache/factor_crowding.json,约半分钟
            ("factor_crowding.py", "factor_crowding", []),
        ]
        if config.WEEKLY_ETF_INTROS:
            # ETF 中文简介(DeepSeek)—— 仅补缺;默认关闭(AFR_WEEKLY_ETF_INTROS)
            weekly_scripts.append(("us_etf_intros.py", "us_etf_intros", []))
        else:
            log("· us_etf_intros 跳过:AFR_WEEKLY_ETF_INTROS 未开启(LLM)")
        for script_name, label, extra_args in weekly_scripts:
            if not os.path.isfile(os.path.join(os.path.dirname(os.path.abspath(__file__)), script_name)):
                log(f"· {label} 跳过:{script_name} 不存在")
                continue
            step(label, lambda s=script_name, a=extra_args: _run_script_subprocess(s, a, timeout_sec=1800)[:120])

        r = sync_v5_weekly(log=log)
        groups = [pre["steps"], r.get("steps") or {}, r.get("weekly_extra") or {}]
        errs = {
            k: str(v.get("error"))[:80]
            for g in groups for k, v in g.items()
            if isinstance(v, dict) and v.get("error")
        }
        ok = not errs
        summary = f"ok={ok} errors={errs or '无'}"
        for k in ("earnings_alerts", "disclosure_dates", "us_etf_profile"):
            if k in pre["steps"] and isinstance(pre["steps"][k], str):
                summary += f" {k}={pre['steps'][k][:60]}"
        log(f"════ weekly 结束 {time.time() - t_all:.0f}s ok={ok} ════")
        log.close()
    elif args.job == "morning":
        from services.scheduler import run_morning_tasks

        summary = run_morning_tasks()
    elif args.job == "technical_retry":
        from services.batch_score_maintenance import retry_technical_no_source

        r = retry_technical_no_source()
        summary = str(r)[:300]
    elif args.job == "warm_cache":
        # 预热 beta-health + IC tab 缓存(CPU密集,独立进程跑不阻塞 API)
        from services.beta_health import get_beta_health
        from services.factor_analysis_cache import warm_ic_tabs

        get_beta_health(force=True)
        warm_ic_tabs()
        summary = "beta-health + IC tabs 已预热"
    elif args.job == "warm_ic_review":
        # IC 稳定性复核(4 个因子 × 240 个日期,只作提醒),打开因子页"合成"时按需在子进程算并落缓存
        from services.ic_stability import warm_ic_review

        warm_ic_review()
        summary = "IC 复核已缓存"
    elif args.job == "warm_decay":
        # 针对单因子的 IC 衰减(18s CPU密集),按需在子进程计算并落缓存
        from services.factor_analysis_cache import cached_by_date, latest_any_factor_date, store
        from services.ic_engine import analyze_factor_decay

        key = f"decay:{args.factor}:{args.fd}"
        res = analyze_factor_decay(args.factor, forward_days=args.fd)
        if isinstance(res, dict) and not res.get("error"):
            store(key, 0, latest_any_factor_date(), res)
        summary = f"decay {args.factor}/{args.fd} 已缓存"
    elif args.job == "regime_l2_l3":
        import sqlite3

        import config
        from migrations import run_migrations
        from services.regime_pipeline import run_regime_l2_l3_pipeline

        conn = sqlite3.connect(config.DB_PATH, timeout=300)
        run_migrations(conn)
        r = run_regime_l2_l3_pipeline(conn, refresh_matrix=True)
        conn.close()
        summary = (
            f"ok={r.get('ok')} bucket={r.get('regime_bucket')} "
            f"primary={r.get('primary_strategy')} matrix={r.get('matrix_refreshed')}"
        )
    elif args.job == "us_daily":  # 美股/ETF 盘后同步(美东时区触发)
        outs = [
            _run_script_subprocess("us_sync.py", ["--quotes-period", "5d"], 1800),
            _run_script_subprocess("us_etf_sync.py", ["--quotes-only"], 600),
        ]
        try:  # D1 / D7:标普 500 成分新交易日追加进 ArcticDB us_market(没有库时脚本自己跳过);失败不影响上面两步
            outs.append("ArcticDB " + _run_script_subprocess("arctic_us_daily_sync.py", [], 600)[:200])
        except Exception as e:  # noqa: BLE001 —— 含下载不全(退出码 2):记 partial,别再显示 ok
            ok = False
            outs.append(f"ArcticDB 美股双写失败:{str(e)[-160:]}")
        summary = " | ".join(outs)[:600]
    else:  # daily
        from services.scheduler import daily_ok, run_daily_tasks

        summary = str(run_daily_tasks())
        ok = daily_ok(summary)  # 行情步失败 / 当天行情不全 / 任何一步报错 → partial;摘要整段输出,长度由调度器控制

    # ok=False 表示作业跑完了但有步骤失败(调度器记为 partial)
    print(json.dumps({"job": args.job, "ok": ok, "summary": summary}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
