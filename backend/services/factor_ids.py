"""派生因子编号分配。

内置因子固定占 F001–F899(评分 F001–F008、技术 F009–F031、辩论 F015,以后扩内置也在这段)。
合成 / 正交 / 表达式 / 组合这些派生因子一律从 F900 起分配。

以前各处用 `MAX(factor_registry 编号)+1`:合成预设第一次跑的时候登记表里只有 F001–F015,
合成因子于是拿到了 F016、F017…,之后每次合成都把 SQLite factor_values 里同编号的
内置技术因子值覆盖掉(2026-12-08 查明)。
"""
from __future__ import annotations

import re
import sqlite3

SYNTH_START = 900
_FID_RE = re.compile(r"F(\d+)")


def is_builtin_id(factor_id: str | None) -> bool:
    """F001–F899 属于内置段,派生因子不能用(也不能沿用登记表里落在这段的旧编号)。"""
    m = _FID_RE.fullmatch(factor_id or "")
    return bool(m) and int(m.group(1)) < SYNTH_START


def allocate_synthetic_ids(conn: sqlite3.Connection, count: int = 1) -> list[str]:
    """从 F900 起取 count 个没登记过的编号(取派生段里最大编号 +1 起连续)。"""
    row = conn.execute(
        """SELECT MAX(CAST(SUBSTR(factor_id, 2) AS INTEGER)) FROM factor_registry
           WHERE factor_id GLOB 'F[0-9]*' AND CAST(SUBSTR(factor_id, 2) AS INTEGER) >= ?""",
        (SYNTH_START,),
    ).fetchone()
    start = max(SYNTH_START, (row[0] or 0) + 1)
    return [f"F{start + i:03d}" for i in range(count)]


def allocate_synthetic_id(conn: sqlite3.Connection) -> str:
    return allocate_synthetic_ids(conn, 1)[0]
