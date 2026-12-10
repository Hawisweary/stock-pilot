"""D8 长写事务汇总:解析 db_util 写出的日志行格式。"""
import logging

import db_util
from scripts import d8_long_tx_report as r


def test_parse_real_format_and_summarize(tmp_path):
    lg = logging.getLogger("d8_fmt_test")
    path = tmp_path / "db_long_tx.log"
    h = logging.FileHandler(path, encoding="utf-8")
    h.setFormatter(logging.Formatter("%(asctime)s pid=%(process)d %(message)s"))  # 同 db_util.install_tx_timer
    lg.addHandler(h)
    for secs, how, origin in [(7.2, "commit", "services/a.py:10:f"), (12.0, "close", "services/a.py:10:f"),
                              (5.5, "rollback", "scripts/b.py:3:g")]:
        lg.warning("[D8] 长写事务 %.1fs(%s)起于 %s", secs, how, origin)
    h.close()
    lines = path.read_text(encoding="utf-8").splitlines() + ["垃圾行"]
    rows = r.parse(lines)
    assert len(rows) == 3 and rows[0]["origin"] == "services/a.py:10:f" and rows[1]["how"] == "close"
    s = r.summarize(rows)
    assert s["次数"] == 3 and s["最长秒"] == 12.0
    top = s["按起点(总时长排序)"][0]
    assert top["起点"] == "services/a.py:10:f" and top["次数"] == 2 and top["结束方式"] == ["close", "commit"]
    assert r.parse(lines, since="2999-01-01") == []
    assert "长写事务 %.1fs(%s)起于 %s" in open(db_util.__file__, encoding="utf-8").read()   # 格式改了要同步改解析


def test_count_locked():
    lines = ["2026-12-10 01:00:00 x database is locked", "2026-12-11 sqlite3.OperationalError: Database is locked", "ok"]
    assert r.count_locked(lines) == {"合计": 2, "按天": {"2026-12-10": 1, "2026-12-11": 1}}
    assert r.count_locked(lines, since="2026-12-11")["合计"] == 1


def test_main_missing_log(tmp_path, capsys):
    assert r.main(["--log", str(tmp_path / "none.log")]) == 0
    assert "日志不存在" in capsys.readouterr().out
