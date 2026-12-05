"""D8 连接工厂(db_util):写事务一开始拿写锁、长写事务计时、write_tx 回滚。临时 SQLite。"""
from __future__ import annotations

import logging
import os
import sqlite3
import sys
import threading
import time

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import db_util  # noqa: E402


@pytest.fixture
def db(tmp_path, monkeypatch):
    import config

    p = str(tmp_path / "t.db")
    monkeypatch.setattr(config, "DB_PATH", p)
    c = db_util.connect_db(write=True)
    c.execute("CREATE TABLE t (k INTEGER PRIMARY KEY, v INTEGER)")
    c.commit()
    c.close()
    return p


def test_write_connection_takes_write_lock_at_begin(db):
    a = db_util.connect_db(write=True)
    a.execute("INSERT INTO t VALUES (1, 1)")                     # 隐式 BEGIN IMMEDIATE,已持有写锁
    assert a.in_transaction
    b = sqlite3.connect(db, timeout=0)
    with pytest.raises(sqlite3.OperationalError):
        b.execute("BEGIN IMMEDIATE")                             # 别人拿不到写锁
    a.commit()
    b.execute("BEGIN IMMEDIATE")
    b.rollback()
    for c in (a, b):
        c.close()


def test_waits_for_lock_instead_of_failing(db):
    held = threading.Event()

    def hold():                                                  # 另一个线程:拿写锁 0.3 秒再提交
        a = db_util.connect_db(write=True)
        a.execute("INSERT INTO t VALUES (1, 1)")
        held.set()
        time.sleep(0.3)
        a.commit()
        a.close()

    th = threading.Thread(target=hold)
    th.start()
    held.wait()
    b = db_util.connect_db(write=True)
    t0 = time.time()
    b.execute("UPDATE t SET v = 2 WHERE k = 1")                  # 等 a 提交后才执行(busy_timeout),不报 locked
    b.commit()
    assert time.time() - t0 >= 0.25
    assert b.execute("SELECT v FROM t").fetchone()[0] == 2
    th.join()
    b.close()


def test_long_transaction_logged(db, monkeypatch, caplog):
    monkeypatch.setattr(db_util, "LONG_TX_SECS", 0.05)
    c = db_util.connect_db(write=True)
    with caplog.at_level(logging.WARNING, logger="afr.db"):
        c.execute("INSERT INTO t VALUES (5, 5)")
        time.sleep(0.08)
        c.commit()
        c.execute("INSERT INTO t VALUES (6, 6)")
        c.commit()                                               # 很快,不记
    msgs = [r.getMessage() for r in caplog.records]
    assert len(msgs) == 1 and "长写事务" in msgs[0] and "test_db_util.py" in msgs[0]
    c.close()


def test_write_tx_commit_and_rollback(db):
    with db_util.write_tx() as c:
        c.execute("INSERT INTO t VALUES (7, 7)")
    with pytest.raises(RuntimeError):
        with db_util.write_tx() as c:
            c.execute("INSERT INTO t VALUES (8, 8)")
            raise RuntimeError("boom")
    r = db_util.connect_db(ro=True)
    assert [x[0] for x in r.execute("SELECT k FROM t ORDER BY k")] == [7]
    with pytest.raises(sqlite3.OperationalError):
        r.execute("INSERT INTO t VALUES (9, 9)")                 # 只读连接
    r.close()
