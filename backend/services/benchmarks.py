"""业绩基准(决策 10):每个策略按风格配一个可交易的指数,写在 strategy_registry 的 benchmark 里,回测和模拟组合共用。

- 用**全收益指数**(含分红):策略净值按复权价算,本来就含分红;拿不含分红的价格指数比,等于每年白送一两个百分点
- 全收益指数当天的数据可能晚出,最后几天用价格指数的涨跌接上
- 必须盖住要比的整段时间,盖不住就返回 None,不拿半段去比(以前的沪深 300 基准只取最近 500 天)
"""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime
from typing import Optional

import pandas as pd

logger = logging.getLogger(__name__)
START = "20140101"
TTL, FAIL_TTL = 1800, 60
MAX_TAIL = 3                                                       # 末尾最多缺几个交易日(按最后的值顶上)

BENCHMARKS: dict[str, dict] = {
    "csi300": {"name": "沪深300", "etf": "510300", "total": "H00300.CSI", "price": "000300.SH"},
    "csi500": {"name": "中证500", "etf": "510500", "total": "H00905.CSI", "price": "000905.SH"},
    "csi800": {"name": "中证800", "etf": "515800", "total": "H00906.CSI", "price": "000906.SH"},
    "csi1000": {"name": "中证1000", "etf": "512100", "total": "H00852.CSI", "price": "000852.SH"},
    "dividend": {"name": "中证红利", "etf": "515080", "total": "H00922.CSI", "price": "000922.CSI"},
}
DEFAULT = "csi500"
_cache: dict[str, tuple[float, Optional[pd.Series]]] = {}
_locks = {k: threading.Lock() for k in BENCHMARKS}


def for_strategy(strategy: Optional[str]) -> str:
    from services.strategy_registry import get_meta

    m = get_meta(strategy or "")
    return m.benchmark if m else DEFAULT


def _daily(ts_code: str, start: str) -> pd.Series:
    from services.tushare_adapter import _pro

    d = _pro().index_daily(ts_code=ts_code, start_date=start, end_date=f"{datetime.now():%Y%m%d}", fields="trade_date,close")
    if d is None or d.empty:
        return pd.Series(dtype=float)
    d = d.dropna().drop_duplicates("trade_date").sort_values("trade_date")
    return pd.Series(d["close"].astype(float).values, index=pd.to_datetime(d["trade_date"]).dt.strftime("%Y-%m-%d"))


def splice(total: pd.Series, price: pd.Series) -> pd.Series:
    """全收益指数最后一天之后,用价格指数的涨跌接上。"""
    if total.empty or total.index[-1] not in price.index:
        return total
    last = total.index[-1]
    tail = price[price.index > last]
    return pd.concat([total, tail / price[last] * total.iloc[-1]]) if len(tail) else total


def series(key: str) -> Optional[pd.Series]:
    """日期 'YYYY-MM-DD' → 全收益点位(2014 年起)。取不到返回 None。结果在进程里缓存半小时。"""
    b = BENCHMARKS[key]
    with _locks[key]:
        hit = _cache.get(key)
        if hit and time.time() - hit[0] < (TTL if hit[1] is not None else FAIL_TTL):
            return hit[1]
        try:
            s = _daily(b["total"], START)
            if s.empty:
                raise RuntimeError("没有数据")
            try:
                s = splice(s, _daily(b["price"], s.index[-1].replace("-", "")))
            except Exception as e:  # noqa: BLE001 —— 接不上最后一天不影响前面
                logger.info("[基准] %s 价格指数取不到:%s", b["name"], str(e)[:80])
        except Exception as e:  # noqa: BLE001
            logger.warning("[基准] %s 取不到:%s", b["name"], str(e)[:80])
            s = hit[1] if hit else None
        _cache[key] = (time.time(), s)
        return s


def aligned(key: str, dates: list[str]) -> Optional[pd.Series]:
    """按 dates(升序)对齐;盖不住开头、末尾缺超过 MAX_TAIL 天、或中间缺得多 → None。"""
    s = series(key) if len(dates) >= 2 else None
    if s is None or s.empty or dates[0] < s.index[0] or sum(d > s.index[-1] for d in dates) > MAX_TAIL:
        return None
    if sum(d not in s.index for d in dates if d <= s.index[-1]) > max(2, len(dates) * 0.02):
        return None
    out = s.reindex(sorted(set(s.index) | set(dates))).ffill().reindex(dates)
    return None if out.isna().any() else out


def backtest_benchmark(key: str, dates: list[str]) -> tuple[Optional[dict], list[dict]]:
    """→ 回测引擎要的 (基准摘要, 每日净值;从 10 万起)。"""
    s = aligned(key, dates)
    if s is None:
        return None, []
    b = BENCHMARKS[key]
    return ({"name": b["name"], "code": b["etf"], "key": key, "total_return": True, "return_pct": round(float(s.iloc[-1] / s.iloc[0] - 1) * 100, 2)},
            [{"date": d, "value": round(float(v / s.iloc[0]) * 100_000, 2)} for d, v in s.items()])
