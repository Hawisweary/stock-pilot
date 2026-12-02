"""新闻 / 公告的完整发布时间(D21 第 0 步)。

`pub_date` 仍是日期(YYYY-MM-DD),口径不变;新增 `pub_time` 存北京时间 `YYYY-MM-DD HH:MM:SS`,
数据源只给日期(或时间是 00:00:00)时为 NULL —— 不知道时分就不编,事件研究要区分盘前 / 盘中 / 盘后。

各源实测(2026-12-02):
- 东财公告 `notice_date` 是公告归属日(盘后发布的算次日,时间恒为 00:00:00),真实发布时刻在 `display_time`
  (如 `2026-11-27 17:35:56:327`,对应 notice_date 2026-11-28)
- 巨潮 `announcementTime` 是毫秒时间戳,只到日期(北京 00:00)→ pub_time 为 NULL
- 东财个股新闻 `date`、akshare `stock_news_em` 的"发布时间"带时分秒
"""
from __future__ import annotations

import re
import sqlite3
from datetime import datetime
from zoneinfo import ZoneInfo

CN_TZ = ZoneInfo("Asia/Shanghai")
_DT_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})[ T](\d{2}):(\d{2})(?::(\d{2}))?")


def normalize_pub_time(raw) -> str | None:
    """各种发布时间写法 → 北京时间 `YYYY-MM-DD HH:MM:SS`;没有时分或时分是 00:00:00 → None。"""
    if raw is None:
        return None
    if isinstance(raw, (int, float)) or (isinstance(raw, str) and raw.strip().isdigit() and len(raw.strip()) >= 12):
        try:
            dt = datetime.fromtimestamp(int(raw) / 1000, CN_TZ)
        except (ValueError, OverflowError, OSError):
            return None
        s = dt.strftime("%Y-%m-%d %H:%M:%S")
    else:
        m = _DT_RE.match(str(raw).strip())
        if not m:
            return None
        s = f"{m.group(1)} {m.group(2)}:{m.group(3)}:{m.group(4) or '00'}"
    return None if s.endswith("00:00:00") else s


_ensured: set[tuple[str, str]] = set()


def ensure_pub_time_column(conn: sqlite3.Connection, table: str) -> None:
    """没跑过迁移 v64 的库(子进程、测试库)也能写 pub_time。每个连接文件每张表只查一次。"""
    key = (str(conn.execute("PRAGMA database_list").fetchone()[2]), table)
    if key in _ensured:
        return
    cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
    if cols and "pub_time" not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN pub_time TEXT")
    if key[0]:  # 内存库(测试)不缓存,每个连接都是新库
        _ensured.add(key)
