"""派生因子编号分配。

内置因子固定占 F001–F899(评分 F001–F008、技术 F009–F031、辩论 F015、财报质量 F032,以后扩内置也在这段)。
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


# ── 因子种类(P2:基础因子和派生因子分开)──────────────────────────────────
# 种类由编号 + 类别推出来,不另存一列:登记表是十几处代码各自 INSERT 的,多一列就多一处会漏填。
KIND_BASE, KIND_SCORE, KIND_NEUTRAL, KIND_EXPRESSION, KIND_COMPOSITE = (
    "base", "score", "neutral", "expression", "composite")
KIND_LABELS = {KIND_BASE: "基础因子", KIND_SCORE: "评分", KIND_NEUTRAL: "中性化",
               KIND_EXPRESSION: "表达式", KIND_COMPOSITE: "合成"}
# F001–F008 是评分系统的分数、F015 是已停用的辩论分:都不是从行情 / 财报直接算的因子
SCORE_IDS = frozenset([f"F{i:03d}" for i in range(1, 9)] + ["F015"])
_KIND_BY_CATEGORY = {"合成": KIND_COMPOSITE, "正交": KIND_COMPOSITE, "中性化": KIND_NEUTRAL,
                     "表达式": KIND_EXPRESSION, "自定义": KIND_EXPRESSION}


def factor_kind(factor_id: str, category: str | None = None) -> str:
    """登记表一行属于哪一种。D3 系统评估只看 base;其余由基础因子派生,单独评估才不会重复计数。

    先看类别:派生因子旧编号落在内置段的(撞号清理前的库)也归到派生。内置段之外、类别认不出的
    一律当表达式,不混进基础因子。
    """
    if category in _KIND_BY_CATEGORY:
        return _KIND_BY_CATEGORY[category]
    if (factor_id or "").endswith("_N"):
        return KIND_NEUTRAL
    if factor_id in SCORE_IDS:
        return KIND_SCORE
    return KIND_BASE if is_builtin_id(factor_id) else KIND_EXPRESSION


def list_factors(conn: sqlite3.Connection, kind: str | None = None) -> list[dict]:
    """登记表全部因子(带 kind / kind_label),可只取一种。"""
    out = []
    for fid, name, cat, formula in conn.execute(
            "SELECT factor_id, name, category, formula FROM factor_registry ORDER BY factor_id"):
        k = factor_kind(fid, cat)
        if kind is None or k == kind:
            out.append({"factor_id": fid, "name": name, "category": cat, "formula": formula,
                        "kind": k, "kind_label": KIND_LABELS[k]})
    return out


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


def merge_output_id(conn: sqlite3.Connection, name: str, formula: str, category: str = "合成") -> tuple[str, bool]:
    """合成因子的输出编号:登记表里已有同名、落在 F900+ 的就沿用(并更新公式),没有才新登记。→ (编号, 是否新建)

    以前只有等权合成按名字沿用,IC_IR / 滚动最优每跑一次都新登记一个编号(开发机 12/8 已有 187 行合成登记,
    F034–F219 都是同名的重复)。F900 以下的同名旧行(撞号的、或 F032–F899 的重复)一律不沿用。
    """
    rows = conn.execute("SELECT factor_id FROM factor_registry WHERE name=? AND category=?", (name, category)).fetchall()
    ids = [r[0] for r in rows if _FID_RE.fullmatch(r[0] or "") and not is_builtin_id(r[0])]
    if ids:
        out = max(ids, key=lambda f: int(f[1:]))
        conn.execute("UPDATE factor_registry SET formula=? WHERE factor_id=?", (formula, out))
        return out, False
    out = allocate_synthetic_id(conn)
    conn.execute("INSERT INTO factor_registry (factor_id, name, category, formula) VALUES (?,?,?,?)",
                 (out, name, category, formula))
    return out, True
