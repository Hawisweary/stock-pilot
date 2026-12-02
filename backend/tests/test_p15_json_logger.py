"""P15 第二批:JSON 日志不再因参数里有异常 / URL 对象而丢行(主机 backend.log 32 处 "Message: '...'")。"""
from __future__ import annotations

import json
import logging
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from services.logger import JsonFormatter  # noqa: E402


class _Url:
    def __init__(self, u):
        self.u = u

    def __repr__(self):
        return f"URL('{self.u}')"

    def __str__(self):
        return self.u


def _rec(msg, args, exc_info=None, **extra):
    r = logging.LogRecord("services.scheduler", logging.WARNING, __file__, 1, msg, args, exc_info)
    for k, v in extra.items():
        setattr(r, k, v)
    return r


def test_exception_arg_serializes_and_msg_is_formatted():
    out = JsonFormatter().format(_rec("[Scheduler] V5 weekly sync failed: %s", (RuntimeError("timeout after 21600s"),)))
    d = json.loads(out)
    assert d["msg"] == "[Scheduler] V5 weekly sync failed: timeout after 21600s"
    assert d["level"] == "WARNING"
    assert "args" not in d and "exc_info" not in d and "levelno" not in d


def test_httpx_style_args():
    out = JsonFormatter().format(
        _rec('HTTP Request: %s %s "%s %d %s"', ("POST", _Url("https://example.com/v1"), "HTTP/1.1", 200, "OK"))
    )
    assert json.loads(out)["msg"] == 'HTTP Request: POST https://example.com/v1 "HTTP/1.1 200 OK"'


def test_exc_info_kept_as_last_line():
    try:
        raise ValueError("boom")
    except ValueError:
        out = JsonFormatter().format(_rec("failed", (), exc_info=sys.exc_info()))
    d = json.loads(out)
    assert d["exc"] == "ValueError: boom"


def test_extra_fields_kept_and_non_serializable_stringified():
    out = JsonFormatter().format(_rec("x", (), job="daily", err=RuntimeError("e")))
    d = json.loads(out)
    assert d["job"] == "daily"
    assert d["err"] == "e"


def test_extra_cannot_override_core_fields():
    d = json.loads(JsonFormatter().format(_rec("real %s", ("msg",))))
    assert d["msg"] == "real msg"
