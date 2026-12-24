"""A 股 6 位代码属于哪个交易所、各行情源的代码写法。以前十来个文件各写一份,"9 开头 = 上海"把北交所的 920xxx 都算错了。

6 / 900(沪 B)→ 上海;4 / 8 / 92 / 93 → 北交所;其余 → 深圳。只用于股票;指数、基金的代码规则不同。
"""
from __future__ import annotations


def exchange(code: str) -> str:
    """→ 'SH' / 'SZ' / 'BJ'。"""
    c = str(code).strip()
    if c.startswith(("4", "8", "92", "93")):
        return "BJ"
    return "SH" if c.startswith(("6", "9")) else "SZ"


def prefixed(code: str) -> str:
    """新浪、腾讯:sh600519 / sz000001 / bj920982。"""
    return exchange(code).lower() + str(code).strip()


def em_secid(code: str) -> str:
    """东方财富:上海 1.,深圳和北交所都是 0.(2026-12-24 实测 0.920982 有数据)。"""
    return ("1." if exchange(code) == "SH" else "0.") + str(code).strip()
