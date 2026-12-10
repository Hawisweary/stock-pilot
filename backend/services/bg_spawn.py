"""后台子进程:同一个 key 同一时间只起一个,并起守护线程 wait() 回收(免得留僵尸)。

以前 API 里直接 Popen 不回收:每次缓存未命中都起一个,结束后变僵尸,主机进程表里一直累积;
重复点同一个因子还会并发起好几个算同样的东西。"""
from __future__ import annotations

import os
import subprocess
import sys
import threading
from typing import Dict, List

_LOCK = threading.Lock()
_RUNNING: Dict[str, subprocess.Popen] = {}
SCRIPTS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts")


def _reap(key: str, proc: subprocess.Popen) -> None:
    try:
        proc.wait()
    finally:
        with _LOCK:
            if _RUNNING.get(key) is proc:
                _RUNNING.pop(key, None)


def spawn_once(key: str, args: List[str]) -> bool:
    """args 是脚本参数(第一个是 scripts/ 下的脚本名)。已有同 key 的在跑就不再起,返回 False。"""
    with _LOCK:
        p = _RUNNING.get(key)
        if p is not None and p.poll() is None:
            return False
        script = os.path.join(SCRIPTS_DIR, args[0])
        proc = subprocess.Popen([sys.executable, script, *args[1:]],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        _RUNNING[key] = proc
    threading.Thread(target=_reap, args=(key, proc), daemon=True, name=f"reap:{key}"[:60]).start()
    return True


def running() -> List[str]:
    with _LOCK:
        return [k for k, p in _RUNNING.items() if p.poll() is None]
