"""D21 第 0 步:新闻 / 公告存完整发布时间(pub_time),pub_date 口径不变。"""
from __future__ import annotations

import os
import sqlite3
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import services.announcement_fetch as af  # noqa: E402
import services.news_fetcher as nf  # noqa: E402
from services.pub_time import normalize_pub_time  # noqa: E402

NEWS_DDL = """CREATE TABLE stock_news (
    id INTEGER PRIMARY KEY AUTOINCREMENT, stock_id INTEGER NOT NULL, title TEXT NOT NULL,
    content TEXT, source TEXT, pub_date TEXT NOT NULL, url TEXT, sentiment_score REAL,
    sentiment_label TEXT, ai_summary TEXT, fetched_at TEXT DEFAULT (datetime('now')),
    event_type TEXT DEFAULT '', UNIQUE(stock_id, title, pub_date))"""
ANN_DDL = """CREATE TABLE stock_announcements (
    id INTEGER PRIMARY KEY AUTOINCREMENT, stock_id INTEGER NOT NULL, title TEXT NOT NULL,
    ann_type TEXT DEFAULT '', pub_date TEXT NOT NULL, url TEXT DEFAULT '', pdf_url TEXT DEFAULT '',
    source TEXT DEFAULT 'eastmoney', art_code TEXT DEFAULT '', event_type TEXT DEFAULT '',
    UNIQUE(stock_id, art_code))"""


class _Resp:
    def __init__(self, d):
        self._d = d

    def json(self):
        return self._d


# ── normalize_pub_time ───────────────────────────────────────────────


def test_normalize_variants():
    assert normalize_pub_time("2026-11-27 17:35:56:327") == "2026-11-27 17:35:56"  # 东财公告 display_time
    assert normalize_pub_time("2026-11-30 10:23:52") == "2026-11-30 10:23:52"
    assert normalize_pub_time("2026-11-30T10:23") == "2026-11-30 10:23:00"
    assert normalize_pub_time("2026-11-30 10:23:52.123") == "2026-11-30 10:23:52"


def test_normalize_no_time_is_none():
    assert normalize_pub_time("2026-11-28") is None
    assert normalize_pub_time("2026-11-28 00:00:00") is None
    assert normalize_pub_time("") is None
    assert normalize_pub_time(None) is None
    assert normalize_pub_time("昨天") is None


def test_normalize_epoch_ms_in_beijing():
    assert normalize_pub_time(1796227200000) is None  # 北京 2026-12-03 00:00(巨潮只到日期)
    assert normalize_pub_time(1796227200000 + (15 * 3600 + 30 * 60) * 1000) == "2026-12-03 15:30:00"
    assert normalize_pub_time("1796227200000") is None


# ── 公告 ─────────────────────────────────────────────────────────────


def test_eastmoney_announcement_uses_display_time(monkeypatch):
    item = {"art_code": "AN1", "title": "董事会决议", "notice_date": "2026-11-28 00:00:00",
            "display_time": "2026-11-27 17:35:56:327", "columns": [{"column_name": "董事会"}]}
    monkeypatch.setattr(af, "get", lambda *a, **k: _Resp({"data": {"list": [item]}}))
    (r,) = af.fetch_announcements_eastmoney("600519", limit=5)
    assert r["pub_date"] == "2026-11-28"  # 归属日口径不变
    assert r["pub_time"] == "2026-11-27 17:35:56"  # 盘后发布,真实时刻


def test_cninfo_date_in_beijing_and_no_time(monkeypatch):
    ann = {"announcementTitle": "公告", "announcementTime": 1796227200000, "announcementId": "1", "adjunctUrl": "a.pdf"}
    monkeypatch.setattr(af, "post", lambda *a, **k: _Resp({"announcements": [ann]}))
    (r,) = af.fetch_announcements_cninfo("600519", limit=5)
    assert r["pub_date"] == "2026-12-03"
    assert r["pub_time"] is None


def test_insert_announcements_adds_column_and_backfills_time():
    conn = sqlite3.connect(":memory:")
    conn.execute(ANN_DDL)  # 旧表,没有 pub_time
    old = {"title": "旧公告", "pub_date": "2026-11-28", "art_code": "AN1"}
    assert af._insert_announcements(conn, 1, [old]) == 1
    assert conn.execute("SELECT pub_time FROM stock_announcements").fetchone()[0] is None
    # 上线后重抓到同一条,带发布时间:不算新增,补上时间
    assert af._insert_announcements(conn, 1, [dict(old, pub_time="2026-11-27 17:35:56")]) == 0
    assert conn.execute("SELECT pub_time FROM stock_announcements").fetchone()[0] == "2026-11-27 17:35:56"
    # 已有时间的不被覆盖
    af._insert_announcements(conn, 1, [dict(old, pub_time="2026-11-27 18:00:00")])
    assert conn.execute("SELECT pub_time FROM stock_announcements").fetchone()[0] == "2026-11-27 17:35:56"
    # 新公告直接带时间
    assert af._insert_announcements(conn, 1, [{"title": "新", "pub_date": "2026-12-02", "art_code": "AN2",
                                               "pub_time": "2026-12-02 19:01:02"}]) == 1


# ── 新闻 ─────────────────────────────────────────────────────────────


def test_news_insert_keeps_date_and_stores_time(tmp_path, monkeypatch):
    db = tmp_path / "n.db"
    sqlite3.connect(db).execute(NEWS_DDL)
    monkeypatch.setattr(nf, "DB_PATH", str(db))
    arts = [
        {"title": "A", "time": "2026-11-30 21:34:55", "source": "em"},  # 东财原始字段
        {"title": "B", "pub_date": "2026-12-01", "source": "x"},  # 只有日期
        {"title": "C", "pub_date": "2026-12-02 09:00:00", "pub_time": float("nan")},  # akshare NaN
    ]
    assert nf._insert_news_rows(1, arts) == 3
    rows = dict(sqlite3.connect(db).execute("SELECT title, pub_date || '|' || COALESCE(pub_time,'') FROM stock_news"))
    assert rows == {"A": "2026-11-30|2026-11-30 21:34:55", "B": "2026-12-01|", "C": "2026-12-02|2026-12-02 09:00:00"}


def test_news_reinsert_backfills_time_not_counted(tmp_path, monkeypatch):
    db = tmp_path / "n.db"
    c = sqlite3.connect(db)
    c.execute(NEWS_DDL)
    c.execute("INSERT INTO stock_news (stock_id, title, pub_date) VALUES (1, 'A', '2026-11-30')")
    c.commit()
    monkeypatch.setattr(nf, "DB_PATH", str(db))
    assert nf._insert_news_rows(1, [{"title": "A", "time": "2026-11-30 21:34:55"}]) == 0
    assert sqlite3.connect(db).execute("SELECT pub_time FROM stock_news").fetchone()[0] == "2026-11-30 21:34:55"


def test_fetch_news_articles_eastmoney_carries_time(monkeypatch):
    import services.data_sources as ds

    monkeypatch.setattr(ds, "eastmoney_stock_news",
                        lambda code, page_size=10: [{"title": "T", "content": "", "time": "2026-12-02 09:00:00", "source": "s"}])
    (a,) = nf._fetch_news_articles("600519", limit=3)
    assert a["pub_date"] == "2026-12-02" and a["pub_time"] == "2026-12-02 09:00:00"


# ── 迁移 ─────────────────────────────────────────────────────────────


def test_migration_v64_tolerates_missing_tables():
    from migrations import _safe_add_column, _table_columns

    conn = sqlite3.connect(":memory:")
    _safe_add_column(conn, "stock_news", "pub_time", "pub_time TEXT")  # 表不存在:不报错
    conn.execute(NEWS_DDL)
    _safe_add_column(conn, "stock_news", "pub_time", "pub_time TEXT")
    _safe_add_column(conn, "stock_news", "pub_time", "pub_time TEXT")  # 重复:不报错
    assert "pub_time" in _table_columns(conn, "stock_news")
