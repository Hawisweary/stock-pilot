"""ML 训练用行情面板加载。"""
from __future__ import annotations

import sqlite3
from collections import defaultdict


def load_quote_panel(db_path: str) -> tuple[dict[str, list], dict[str, int], list[str]]:
    from services.research_quotes import use_arctic

    if use_arctic():
        return _arctic_quote_panel(db_path)
    conn = sqlite3.connect(db_path)
    dates = [
        r[0]
        for r in conn.execute(
            "SELECT DISTINCT trade_date FROM stock_daily_quotes ORDER BY trade_date"
        ).fetchall()
    ]
    by_code: dict[str, list] = defaultdict(list)
    code_to_id: dict[str, int] = {}
    for r in conn.execute(
        """SELECT s.id, s.code, q.trade_date,
                  COALESCE(q.adj_close, q.close), q.volume,
                  COALESCE(q.high, q.close), COALESCE(q.low, q.close),
                  COALESCE(q.turnover, 0), COALESCE(q.amount, 0)
           FROM stock_daily_quotes q JOIN stocks s ON q.stock_id=s.id
           WHERE s.is_active=1 AND COALESCE(q.adj_close, q.close) IS NOT NULL
           ORDER BY s.code, q.trade_date"""
    ).fetchall():
        code_to_id[r[1]] = int(r[0])
        by_code[r[1]].append(
            (r[2], float(r[3]), float(r[4] or 0), float(r[5]), float(r[6]), float(r[7]), float(r[8]))
        )
    conn.close()
    return by_code, code_to_id, dates


def _arctic_quote_panel(db_path: str) -> tuple[dict[str, list], dict[str, int], list[str]]:
    """同 load_quote_panel,行情取 ArcticDB(AFR_RESEARCH_ENGINE=arctic,D7 第 1 批):
    收 / 高 / 低都是前复权价(SQLite 分支只有收盘是复权价)、量为股、换手率 %、成交额元。

    起点默认和 SQLite 日线最早一天相同(先做同口径对比;2015 年起全量约 1200 万行,按元组存要好几 GB);
    要用更长历史设 AFR_RESEARCH_ML_START=YYYY-MM-DD。股票池 = stocks 表 is_active=1。
    """
    import os

    from services.research_quotes import arctic_quotes, arctic_trade_dates, stock_codes

    start = os.getenv("AFR_RESEARCH_ML_START")
    if not start:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        try:
            start = conn.execute("SELECT MIN(trade_date) FROM stock_daily_quotes").fetchone()[0]
        finally:
            conn.close()
    code_to_id = stock_codes(active_only=True, db_path=db_path)
    df = arctic_quotes(start, None, columns=("close", "volume", "high", "low", "turnover", "amount"),
                       codes=list(code_to_id))
    df = df[df["close"].notna()]
    hi = df["high"].fillna(df["close"])
    lo = df["low"].fillna(df["close"])
    by_code: dict[str, list] = defaultdict(list)
    for row in zip(df["code"], df["trade_date"], df["close"].astype(float), df["volume"].fillna(0).astype(float),
                   hi.astype(float), lo.astype(float), df["turnover"].fillna(0).astype(float),
                   df["amount"].fillna(0).astype(float)):
        by_code[row[0]].append(row[1:])
    used = {c: code_to_id[c] for c in by_code}
    return by_code, used, arctic_trade_dates(start, None)
