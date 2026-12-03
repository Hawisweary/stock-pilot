"""时序存储抽象 — SQLite(默认)/ ArcticDB(D7,AFR_DATA_ENGINE=arctic)"""
from __future__ import annotations

import sqlite3
from typing import List, Optional, Protocol

from config import DB_PATH, DATA_ENGINE


class TimeSeriesStore(Protocol):
    def read_bars(
        self,
        codes: Optional[List[str]] = None,
        start: Optional[str] = None,
        end: Optional[str] = None,
        stock_id: Optional[int] = None,
        limit: Optional[int] = None,
    ) -> list[dict]:
        ...


class SQLiteStore:
    """只读行情访问(只读副本 afr_read.db 已停用,P4;直接读主库,WAL 可并发读)"""

    def __init__(self, db_path: Optional[str] = None):
        self.path = db_path or DB_PATH

    def read_bars(
        self,
        codes: Optional[List[str]] = None,
        start: Optional[str] = None,
        end: Optional[str] = None,
        stock_id: Optional[int] = None,
        limit: Optional[int] = None,
    ) -> list[dict]:
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        q = """SELECT s.code, s.name, q.trade_date, q.open, q.high, q.low, q.close, q.volume, q.stock_id
               FROM stock_daily_quotes q JOIN stocks s ON q.stock_id = s.id
               WHERE q.close IS NOT NULL"""
        args: list = []
        if stock_id:
            q += " AND q.stock_id=?"
            args.append(stock_id)
        if codes:
            placeholders = ",".join("?" * len(codes))
            q += f" AND s.code IN ({placeholders})"
            args.extend(codes)
        if start:
            q += " AND q.trade_date >= ?"
            args.append(start)
        if end:
            q += " AND q.trade_date <= ?"
            args.append(end)
        q += " ORDER BY q.trade_date"
        if limit:
            q += " LIMIT ?"
            args.append(limit)
        rows = [dict(r) for r in conn.execute(q, args).fetchall()]
        conn.close()
        return rows


class ArcticStore:
    """ArcticDB 日线(原始价,与 SQLite stock_daily_quotes 同单位)。名称、stock_id 从 SQLite stocks 表只读查。"""

    def __init__(self, uri: Optional[str] = None, db_path: Optional[str] = None):
        self.uri = uri
        self.path = db_path or DB_PATH

    def _stocks(self) -> dict[str, tuple[int, str]]:
        conn = sqlite3.connect(f"file:{self.path}?mode=ro", uri=True, timeout=30)
        try:
            return {code: (sid, name) for sid, code, name in conn.execute("SELECT id, code, name FROM stocks")}
        finally:
            conn.close()

    def read_bars(
        self,
        codes: Optional[List[str]] = None,
        start: Optional[str] = None,
        end: Optional[str] = None,
        stock_id: Optional[int] = None,
        limit: Optional[int] = None,
    ) -> list[dict]:
        from services import arctic_store as st

        stocks = self._stocks()
        if stock_id:
            code = next((c for c, (sid, _) in stocks.items() if sid == stock_id), None)
            if code is None:
                return []
            codes = [code] if not codes else [c for c in codes if c == code]
            if not codes:
                return []
        df = st.read_daily(start=start, end=end, codes=codes, columns=["open", "high", "low", "close", "volume"],
                           lib=st.get_library(uri=self.uri))
        if df.empty:
            return []
        df = df[df["close"].notna()].reset_index()
        df["code"] = df["ts_code"].str[:6]
        df = df[df["code"].isin(stocks)]  # 与 SQLite 版一致:只返回 stocks 表里有的股票
        df = df.sort_values(["trade_date", "code"], kind="stable")
        if limit:
            df = df.head(limit)
        rows = []
        for r in df.itertuples(index=False):
            sid, name = stocks[r.code]
            rows.append({"code": r.code, "name": name, "trade_date": r.trade_date.strftime("%Y-%m-%d"),
                         "open": r.open, "high": r.high, "low": r.low, "close": r.close,
                         "volume": r.volume, "stock_id": sid})
        return rows


def get_timeseries_store() -> TimeSeriesStore:
    if DATA_ENGINE == "dolphindb":
        raise NotImplementedError("DolphinDB 尚未启用，请保持 AFR_DATA_ENGINE=sqlite")
    if DATA_ENGINE == "arctic":
        return ArcticStore()
    return SQLiteStore()
