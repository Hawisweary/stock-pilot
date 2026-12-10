"""IC 稳定性复核 —— 只作提醒,不挡任何流程(P16 改法 2,Harry 12/9 定)。

以前:最近 60 个日期、按天 IR ≥ 0.15 就判"稳定",并作为每晚预设合成的门槛。20 日期限下相邻两天标签重叠 19 天,
60 个日期只相当于约 3 个独立样本,IR 0.15 换成 t 约 1.2,判定几乎是随机的,合成时有时无。
现在:每个因子按 Newey-West t(滞后 forward_days−1)和有效样本 n_eff ≈ n / forward_days 判 ——
n_eff ≥ 10 且 |NW t| ≥ 2 才算稳定;n_eff 不够显示"样本不足"。日期数默认 12 × forward_days(20 日 → 240 个)。
结果按数据日期缓存;因子页打开「合成」时缺缓存就起子进程算(warm_ic_review),接口和合成只读缓存,不现算。
"""
from __future__ import annotations

from typing import List

from services.ic_engine import N_EFF_MIN, NW_T_MIN, analyze_factor_id

DEFAULT_REVIEW_FACTORS: List[str] = ["F010", "F011", "F012", "F013"]
MIN_STABLE_FACTORS = 2
DATES_PER_HORIZON = 12
CACHE_KEY = "ic:review:20"


def default_max_dates(forward_days: int) -> int:
    return max(60, DATES_PER_HORIZON * max(1, int(forward_days)))


def review_factor_ic(
    factor_ids: List[str] | None = None,
    forward_days: int = 20,
    max_dates: int | None = None,
) -> dict:
    factor_ids = factor_ids or DEFAULT_REVIEW_FACTORS
    max_dates = max_dates or default_max_dates(forward_days)
    reviews = []
    stable_count = short_count = 0
    for fid in factor_ids:
        r = analyze_factor_id(fid, forward_days=forward_days, max_dates=max_dates)
        sig = r.get("significance") or {}
        sample_ok = bool(sig.get("sample_ok"))
        stable = bool(sig.get("significant"))
        stable_count += stable
        short_count += not sample_ok
        reviews.append(
            {
                "factor_id": fid,
                "n_periods": r.get("n_periods") or 0,
                "mean_ic": r.get("mean_ic"),
                "ir": r.get("ir"),
                "ic_positive_ratio": r.get("ic_positive_ratio"),
                "nw_t": sig.get("nw_t"),
                "n_eff": sig.get("n_eff"),
                "status": "stable" if stable else ("insufficient_sample" if not sample_ok else "not_significant"),
                "stable": stable,
                "error": r.get("error"),
            }
        )
    return {
        "factors": reviews,
        "stable_count": stable_count,
        "insufficient_count": short_count,
        "min_stable_required": MIN_STABLE_FACTORS,
        "ic_stable_ready": stable_count >= MIN_STABLE_FACTORS,
        "rule": f"n_eff ≥ {N_EFF_MIN} 且 |NW t| ≥ {NW_T_MIN};只作提醒,不挡合成",
        "forward_days": forward_days,
        "max_dates": max_dates,
    }


_proc = None  # 按需计算的子进程(同一时间只起一个)


def _spawn_warm() -> None:
    global _proc
    import os
    import subprocess
    import sys
    import threading

    if _proc is not None and _proc.poll() is None:
        return
    script = os.path.join(os.path.dirname(os.path.dirname(__file__)), "scripts", "run_scheduled_job.py")
    _proc = subprocess.Popen([sys.executable, script, "warm_ic_review"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    threading.Thread(target=_proc.wait, daemon=True, name="ic_review_reaper").start()  # 回收,免得留僵尸


def cached_ic_review(spawn: bool = True) -> dict:
    """只读缓存(按数据日期);没有就返回 {"pending": True},spawn=True 时起子进程去算(不在 API 进程现算)。"""
    from services.factor_analysis_cache import cached_by_date

    r = cached_by_date(CACHE_KEY, review_factor_ic, allow_inprocess=False)
    if r.get("pending") and spawn:
        try:
            _spawn_warm()
        except Exception:
            pass
    return r


def warm_ic_review() -> None:
    from services.factor_analysis_cache import cached_by_date

    cached_by_date(CACHE_KEY, review_factor_ic)


def is_ic_stable() -> bool | None:
    """升级面板用:读缓存;还没算出来返回 None。"""
    r = cached_ic_review(spawn=False)
    return None if r.get("pending") else bool(r.get("ic_stable_ready"))
