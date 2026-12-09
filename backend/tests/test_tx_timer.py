"""D8:裸 sqlite3.connect 也计时(只计时、不改行为),各种结束事务的写法都能正确收尾。"""
import logging
import sqlite3

import db_util


def _conn(tmp_path):
    c = sqlite3.connect(str(tmp_path / "t.db"))   # 裸连接:config 导入时已装计时
    c.execute("CREATE TABLE t (x INT)")
    c.commit()
    return c


def _msgs(caplog):
    return [r.getMessage() for r in caplog.records if "[D8] 长写事务" in r.getMessage()]


def test_bare_connect_is_timed_and_unchanged(tmp_path):
    assert db_util._installed
    c = _conn(tmp_path)
    assert isinstance(c, db_util.TimedConnection)
    assert c.isolation_level == ""                      # 事务开法没变
    c.execute("INSERT INTO t VALUES (1)")
    assert c.in_transaction and c._tx_start is not None
    c.commit()
    assert c._tx_start is None
    c.close()


def test_every_way_of_ending_a_tx_is_logged_once(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(db_util, "LONG_TX_SECS", 0.0)
    caplog.set_level(logging.WARNING, logger="afr.db")
    c = _conn(tmp_path)
    caplog.clear()
    with c:                                             # with 块在 C 层提交
        c.execute("INSERT INTO t VALUES (1)")
    assert c._tx_start is None
    c.execute("INSERT INTO t VALUES (2)")
    c.execute("COMMIT")                                 # SQL 文本提交
    assert c._tx_start is None
    c.execute("INSERT INTO t VALUES (3)")
    c.executescript("INSERT INTO t VALUES (4);")        # 脚本前自动提交
    assert c._tx_start is None
    c.execute("INSERT INTO t VALUES (5)")
    c.rollback()
    c.execute("SELECT * FROM t").fetchall()             # 只读不开事务
    c.close()
    got = _msgs(caplog)
    assert len(got) == 4, got
    assert any("with 块结束" in m for m in got) and any("语句结束" in m for m in got)
    assert all("test_tx_timer.py" in m for m in got)    # 起点指向调用方


def test_caller_factory_is_respected(tmp_path):
    class Mine(sqlite3.Connection):
        pass

    c = sqlite3.connect(str(tmp_path / "m.db"), factory=Mine)
    assert type(c) is Mine
    c.close()


def test_install_is_idempotent():
    assert db_util.install_tx_timer() is False


def test_reload_does_not_stack_wrappers(tmp_path):
    import importlib

    for _ in range(3):
        importlib.reload(db_util)
    c = sqlite3.connect(str(tmp_path / "r.db"))
    assert isinstance(c, db_util.TimedConnection)
    assert sqlite3._afr_real_connect.__module__ != "db_util"
    c.close()
