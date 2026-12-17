"""ArcticDB 财报库 → SQLite financial_reports / financial_indicators(评分和页面读的两张表)。

为什么要有:每日任务两处调 tushare_bulk_backfill 都带 --skip-financials,别处也没有同步,评分用的财报停在
2026 一季报。ArcticDB 里有完整的(分页取全、保留更正版本),从那里同步,不另外抓一遍。

口径(和表里原有的 Tushare 行一致):
- 每只股票每个报告期取"截至今天已公告的最新版本"(合并报表 + 调整合并报表),数值是年初到期末的累计值;
  report_type:12-31 为 annual,其余 quarterly。
- financial_indicators.debt_to_equity 存的是**资产负债率(%)**,不是负债 / 权益(列名是历史遗留)。
- UPSERT:新值非空才覆盖,新值为空保留原值;其它列(利息保障倍数、PE 等)不动。没有任何指标的不建空行。
"""
from __future__ import annotations

import re
from datetime import date

import pandas as pd

REPORT_FIELDS = {
    "income": {"revenue": "revenue", "total_revenue": "operating_revenue", "n_income": "net_profit",
               "n_income_attr_p": "net_profit_parent", "operate_profit": "operating_profit",
               "basic_eps": "eps", "rd_exp": "rd_exp"},
    "balancesheet": {"total_assets": "total_assets", "total_liab": "total_liabilities",
                     "total_hldr_eqy_exc_min_int": "total_equity", "total_cur_assets": "current_assets",
                     "total_cur_liab": "current_liabilities", "money_cap": "money_cap",
                     "accounts_receiv": "accounts_receivable", "inventories": "inventories",
                     "goodwill": "goodwill", "fix_assets": "fix_assets"},
    "cashflow": {"n_cashflow_act": "operating_cf", "n_cashflow_inv_act": "investing_cf",
                 "n_cash_flows_fnc_act": "financing_cf"},
}
INDICATOR_FIELDS = {"roe": "roe", "roa": "roa", "grossprofit_margin": "gross_margin",
                    "netprofit_margin": "net_margin", "debt_to_assets": "debt_to_equity",
                    "current_ratio": "current_ratio"}
REPORT_COLS = [c for m in REPORT_FIELDS.values() for c in m.values()]
INDICATOR_COLS = list(INDICATOR_FIELDS.values())
REP_KEY = ("stock_id", "period_end_date", "report_type")
IND_KEY = ("stock_id", "calc_date")


def recent_periods(n: int, today: date | None = None) -> list[str]:
    """到今天为止最近 n 个报告期末(YYYYMMDD,旧的在前)。"""
    t = (today or date.today()).strftime("%Y%m%d")
    out = [f"{y}{md}" for y in range(int(t[:4]) - n // 4 - 1, int(t[:4]) + 1) for md in ("0331", "0630", "0930", "1231")]
    return [p for p in out if p <= t][-n:]


def _num(v):
    return None if v is None or pd.isna(v) else float(v)


def build_rows(conn, periods: list[str], as_of=None, lib=None) -> dict[str, list[dict]]:
    """读 ArcticDB,拼成两张表的行(只含在册股票)。不写任何库。"""
    from services import cn_fundamentals as fin

    as_of = as_of or date.today()
    ids = {str(r[1]): int(r[0]) for r in conn.execute("SELECT id, code FROM stocks WHERE is_active=1")}
    reports: list[dict] = []
    indicators: list[dict] = []
    for p in periods:
        pe = f"{p[:4]}-{p[4:6]}-{p[6:]}"
        rtype = "annual" if p.endswith("1231") else "quarterly"
        rows: dict[int, dict] = {}
        for stmt, fields in REPORT_FIELDS.items():
            df = fin.pit_fundamentals(as_of, fields=list(fields), statement=stmt, period=p, lib=lib)
            for r in df.reset_index().to_dict("records") if len(df) else []:
                sid = ids.get(str(r["ts_code"])[:6])
                if sid is None:
                    continue
                d = rows.setdefault(sid, {"stock_id": sid, "period_end_date": pe, "report_type": rtype})
                d.update({col: _num(r.get(src)) for src, col in fields.items()})
                if stmt == "income" and pd.notna(r.get("ann_date")):
                    d["report_date"] = pd.Timestamp(r["ann_date"]).strftime("%Y-%m-%d")
        for d in rows.values():
            if any(d.get(c) is not None for c in REPORT_COLS):
                d.setdefault("report_date", pe)
                reports.append({c: d.get(c) for c in (*REP_KEY, "report_date", *REPORT_COLS)})
        df = fin.pit_fundamentals(as_of, fields=list(INDICATOR_FIELDS), statement="fina_indicator", period=p, lib=lib)
        for r in df.reset_index().to_dict("records") if len(df) else []:
            sid = ids.get(str(r["ts_code"])[:6])
            vals = {col: _num(r.get(src)) for src, col in INDICATOR_FIELDS.items()}
            if sid is not None and any(v is not None for v in vals.values()):
                indicators.append({"stock_id": sid, "calc_date": pe, **vals})
    return {"reports": reports, "indicators": indicators}


def _upsert(conn, table: str, key: tuple, rows: list[dict]) -> int:
    if not rows:
        return 0
    cols = list(rows[0])
    sets = ", ".join(f"{c}=COALESCE(excluded.{c}, {c})" for c in cols if c not in key)
    conn.executemany(
        f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))}) "
        f"ON CONFLICT({', '.join(key)}) DO UPDATE SET {sets}",
        [tuple(r[c] for c in cols) for r in rows])
    return len(rows)


def write_rows(conn, rows: dict[str, list[dict]]) -> dict:
    """UPSERT 两张表,不提交(由调用方管事务)。"""
    return {"reports": _upsert(conn, "financial_reports", REP_KEY, rows["reports"]),
            "indicators": _upsert(conn, "financial_indicators", IND_KEY, rows["indicators"])}


def diff(conn, rows: dict[str, list[dict]], tol: float = 0.01) -> list[dict]:
    """逐报告期:要写几行、其中新增几行、原来为空补上几格、原有数值改动超过 tol(相对)的几格。"""
    out: dict[tuple, dict] = {}
    for table, key, cols, part in (("financial_reports", REP_KEY, REPORT_COLS, "reports"),
                                   ("financial_indicators", IND_KEY, INDICATOR_COLS, "indicators")):
        pcol = key[1]
        for pe in sorted({r[pcol] for r in rows[part]}):
            cur = conn.execute(f"SELECT {', '.join(key)}, {', '.join(cols)} FROM {table} WHERE {pcol}=?", (pe,)).fetchall()
            old = {tuple(r[:len(key)]): r[len(key):] for r in cur}
            s = out[(table, pe)] = {"table": table, "period": pe, "rows": 0, "new": 0, "filled": 0, "changed": 0}
            for r in rows[part]:
                if r[pcol] != pe:
                    continue
                s["rows"] += 1
                o = old.get(tuple(r[k] for k in key))
                if o is None:
                    s["new"] += 1
                    continue
                for c, ov in zip(cols, o):
                    v = r[c]
                    if v is None:
                        continue
                    if ov is None:
                        s["filled"] += 1
                    elif abs(v - ov) > tol * max(abs(ov), 1e-9):
                        s["changed"] += 1
    return list(out.values())


def _names(tag: str) -> dict[str, str]:
    if not re.fullmatch(r"\d{8}[a-z]?", tag or ""):
        raise SystemExit(f"TAG 要像 20261220(或 20261220b),收到 {tag!r}")
    return {t: f"{t}_finsync_bak_{tag}" for t in ("financial_reports", "financial_indicators")}


def _exists(conn, name: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def apply(conn, rows: dict[str, list[dict]], tag: str) -> dict:
    """备份涉及报告期的原有行 + 记下写过的键,再 UPSERT;一个事务,出错整体回滚。"""
    names = _names(tag)
    if any(_exists(conn, n) or _exists(conn, n + "_keys") for n in names.values()):
        raise SystemExit(f"备份表 {list(names.values())} 已存在,未写库,停下")
    if not rows["reports"] or not rows["indicators"]:
        raise SystemExit("没有可写的财报行,未写库,停下")
    try:
        conn.execute("BEGIN IMMEDIATE")
        for (table, bak), key, part in zip(names.items(), (REP_KEY, IND_KEY), ("reports", "indicators")):
            conn.execute(f"CREATE TABLE {bak}_keys ({', '.join(key)}, PRIMARY KEY ({', '.join(key)}))")
            conn.executemany(f"INSERT INTO {bak}_keys VALUES ({', '.join('?' * len(key))})",
                             [tuple(r[k] for k in key) for r in rows[part]])
            on = " AND ".join(f"t.{k}=b.{k}" for k in key)
            conn.execute(f"CREATE TABLE {bak} AS SELECT t.* FROM {table} t JOIN {bak}_keys b ON {on}")
        res = write_rows(conn, rows)
        conn.commit()
    except BaseException:
        if conn.in_transaction:
            conn.rollback()
        raise
    return {**res, "backup": list(names.values())}


def restore(conn, tag: str) -> dict:
    """删掉那次写过的行,放回备份的原有行(同一事务)。"""
    names = _names(tag)
    if not all(_exists(conn, n) and _exists(conn, n + "_keys") for n in names.values()):
        raise SystemExit(f"找不到备份表 {list(names.values())}")
    res = {}
    try:
        conn.execute("BEGIN IMMEDIATE")
        for (table, bak), key in zip(names.items(), (REP_KEY, IND_KEY)):
            on = " AND ".join(f"b.{k}={table}.{k}" for k in key)
            conn.execute(f"DELETE FROM {table} WHERE EXISTS (SELECT 1 FROM {bak}_keys b WHERE {on})")
            res[table] = conn.execute(f"INSERT INTO {table} SELECT * FROM {bak}").rowcount
        conn.commit()
    except BaseException:
        if conn.in_transaction:
            conn.rollback()
        raise
    return res
