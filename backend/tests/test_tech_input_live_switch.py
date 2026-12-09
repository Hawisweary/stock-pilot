"""V5 技术面的行情输入跟 AFR_TECH_INPUT 开关走(arctic → ArcticDB 前复权,默认 → SQLite 原样)。"""
from services import batch_score_compute as bsc
from services import live_quotes as lq


def test_switch_on_reads_live_quotes_oldest_first(monkeypatch):
    monkeypatch.setenv("AFR_TECH_INPUT", "arctic")
    newest_first = [(f"2026-10-{30 - i:02d}", 10.0, 11.0, 9.0, 10.0 + i, 1e5) for i in range(25)]
    seen = {}

    def fake_rows(sid, n, cols, **kw):
        seen["args"] = (sid, tuple(cols))
        return newest_first

    monkeypatch.setattr(lq, "rows", fake_rows)
    df = bsc._quotes_df_from_db(7)
    assert seen["args"] == (7, ("trade_date", "open", "high", "low", "close", "volume"))
    assert df.index.is_monotonic_increasing and len(df) == 25
    assert df["close"].iloc[-1] == 10.0 and df["close"].iloc[0] == 34.0


def test_switch_off_never_touches_live(monkeypatch, tmp_path):
    import sqlite3

    import config

    monkeypatch.delenv("AFR_TECH_INPUT", raising=False)
    monkeypatch.setenv("AFR_LIVE_ENGINE", "arctic")  # 只开 live 开关不影响技术面
    db = tmp_path / "q.db"
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE stock_daily_quotes (stock_id INT, trade_date TEXT, open REAL, high REAL, low REAL, close REAL, volume REAL)")
    c.executemany("INSERT INTO stock_daily_quotes VALUES (1, ?, 1, 1, 1, ?, 1)", [(f"2026-10-{d:02d}", d) for d in range(1, 26)])
    c.commit(); c.close()
    monkeypatch.setattr(config, "DB_PATH", str(db))
    monkeypatch.setattr(lq, "rows", lambda *a, **k: (_ for _ in ()).throw(AssertionError("不该读 ArcticDB")))
    df = bsc._quotes_df_from_db(1)
    assert len(df) == 25 and df["close"].iloc[-1] == 25
