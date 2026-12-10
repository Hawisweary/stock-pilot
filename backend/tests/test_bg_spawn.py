"""后台子进程:同 key 不重复起、结束后回收(不留僵尸)。"""
import os
import time

from services import bg_spawn


def test_spawn_once_dedup_and_reap(tmp_path, monkeypatch):
    (tmp_path / "s.py").write_text("import time; time.sleep(0.5)\n")
    monkeypatch.setattr(bg_spawn, "SCRIPTS_DIR", str(tmp_path))
    assert bg_spawn.spawn_once("k", ["s.py"]) is True
    assert bg_spawn.spawn_once("k", ["s.py"]) is False        # 同 key 在跑,不再起
    pid = bg_spawn._RUNNING["k"].pid
    for _ in range(50):
        if "k" not in bg_spawn.running() and "k" not in bg_spawn._RUNNING:
            break
        time.sleep(0.05)
    assert "k" not in bg_spawn._RUNNING
    try:                                                      # 已被 wait() 回收:pid 不再是本进程的子进程
        os.waitpid(pid, os.WNOHANG)
        reaped = False
    except ChildProcessError:
        reaped = True
    assert reaped
    assert bg_spawn.spawn_once("k", ["s.py"]) is True         # 跑完可以再起
