"""因子正交化(按日截面)。两种方法:

- lowdin(默认):对称正交化,Z · C^(-1/2)。和传入顺序无关,每个输出都尽量贴近自己原来的因子。
- sequential:按 factor_ids 的顺序逐个剥离(QR,等价于修正 Gram-Schmidt)。第一个原样保留,后面的只剩前面
  解释不了的部分 —— 顺序就是结论的一部分:风格因子(市值 / 价值)放前面,Alpha 按 IC 从高到低放后面。

2026-12-23 以前这里写着 Löwdin,实际是经典 Gram-Schmidt(结果取决于传参顺序,而且没先减均值);那时算出的
"正交"因子登记里没有 method 字段,重跑会另给编号,不会接着写在旧值后面。
"""
from __future__ import annotations

import json
import sqlite3
from typing import List, Optional

import numpy as np

METHODS = ("lowdin", "sequential")
MIN_STOCKS = 8
EIG_FLOOR = 1e-6     # 相关矩阵最小特征值低于它 = 有因子能被其余的完全表示,正交化没有意义


def zscore(x: np.ndarray) -> np.ndarray:
    sd = x.std(axis=0)
    return (x - x.mean(axis=0)) / np.where(sd > 0, sd, np.nan)


def vif(corr: np.ndarray) -> np.ndarray:
    """每个因子的方差膨胀系数(相关矩阵逆的对角线):<5 可接受,5–10 偏高,≥10 必须先正交。"""
    return np.diag(np.linalg.inv(corr))


def orthogonalize(x: np.ndarray, method: str = "lowdin") -> Optional[np.ndarray]:
    """x:股票 × 因子 → 标准化后正交的同形矩阵(每列均值 0、标准差 1、两两不相关);共线或有常数列时返回 None。"""
    z = zscore(x)
    if np.isnan(z).any():
        return None
    corr = z.T @ z / len(z)
    val, vec = np.linalg.eigh(corr)
    if val[0] < EIG_FLOOR:
        return None
    if method == "lowdin":
        return z @ (vec / np.sqrt(val)) @ vec.T
    q, r = np.linalg.qr(z)
    return q * np.sign(np.diag(r)) * np.sqrt(len(z))     # 符号和原因子一致


def _output_ids(conn: sqlite3.Connection, names: List[str], formulas: List[str]) -> List[str]:
    """名字和公式(来源、因子集合、方法)都相同的沿用旧编号,否则从 F900 起新登记。"""
    from services.factor_ids import allocate_synthetic_id, is_builtin_id

    out = []
    for name, formula in zip(names, formulas):
        old = [r[0] for r in conn.execute(
            "SELECT factor_id FROM factor_registry WHERE category='正交' AND name=? AND formula=?", (name, formula))
            if not is_builtin_id(r[0])]
        fid = old[0] if old else allocate_synthetic_id(conn)
        if not old:
            conn.execute("INSERT INTO factor_registry (factor_id, name, category, formula) VALUES (?,?,?,?)",
                         (fid, name, "正交", formula))
        out.append(fid)
    return out


def orthogonalize_factors(factor_ids: List[str], name_prefix: str = "ortho", max_dates: Optional[int] = 60,
                          method: str = "lowdin") -> dict:
    """对多因子按日正交化,各输出一个正交因子(F900 起)。"""
    from services.factor_factory import _upsert_factor, init_factor_store

    if method not in METHODS:
        return {"error": f"method 只能是 {' / '.join(METHODS)}"}
    if len(set(factor_ids)) != len(factor_ids):
        return {"error": "因子有重复"}
    if len(factor_ids) < 2:
        return {"error": "至少 2 个因子"}

    conn = init_factor_store()
    try:
        ph = ",".join("?" * len(factor_ids))
        dates = sorted(r[0] for r in conn.execute(
            f"""SELECT date FROM factor_values WHERE factor_id IN ({ph})
                GROUP BY date HAVING COUNT(DISTINCT factor_id)=?
                ORDER BY date DESC LIMIT ?""",
            (*factor_ids, len(factor_ids), max_dates or 9999)))

        days, vifs, collinear = [], [], 0
        for dt in dates:
            by_stock: dict[int, dict[str, float]] = {}
            for sid, fid, val in conn.execute(
                    f"""SELECT stock_id, factor_id, value FROM factor_values
                        WHERE date=? AND factor_id IN ({ph}) AND value IS NOT NULL""", (dt, *factor_ids)):
                by_stock.setdefault(sid, {})[fid] = float(val)
            stocks = [s for s, d in by_stock.items() if len(d) == len(factor_ids)]
            if len(stocks) < MIN_STOCKS:
                continue
            x = np.array([[by_stock[s][f] for f in factor_ids] for s in stocks])
            ortho = orthogonalize(x, method)
            if ortho is None:
                collinear += 1
                continue
            vifs.append(vif(np.corrcoef(x.T)))
            days.append((dt, stocks, ortho))
        if not days:
            return {"error": "没有可用的日期" + (f"({collinear} 天因子之间完全共线,去掉其中一个再算)" if collinear else "")}

        formulas = [json.dumps({"source": f, "orthogonal_set": factor_ids, "method": method}, ensure_ascii=False)
                    for f in factor_ids]
        out_ids = _output_ids(conn, [f"{name_prefix}_{f}" for f in factor_ids], formulas)
        snap = None
        if len(days) > 1:
            from services.factor_snapshot import compare, take

            conn.commit()                                    # 留底时不占写锁
            snap = take(conn, out_ids, f"重新正交化 {'+'.join(factor_ids)}", since=days[0][0])
        writes = 0
        for dt, stocks, ortho in days:
            for sid, row in zip(stocks, ortho):
                for fid, v in zip(out_ids, row):
                    _upsert_factor(conn, sid, dt, fid, float(v))
                    writes += 1
        conn.commit()
        changes = compare(conn, snap) if snap else None
    finally:
        conn.close()
    v = np.mean(vifs, axis=0)
    return {
        "method": method,
        "input_factors": factor_ids,
        "output_factors": out_ids,
        "changes": changes,
        "dates_processed": len(days),
        "dates_collinear": collinear,
        "cells_written": writes,
        "vif_before": {f: round(float(x), 2) for f, x in zip(factor_ids, v)},
    }
