"""D18 事件日历:财经日历解析、合并、规则日期、公司事件、交易日历用完。不联网,临时 SQLite。"""
from __future__ import annotations

import os
import sqlite3
import sys
from datetime import date, timedelta

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import migrations  # noqa: E402
from services import event_calendar as ec  # noqa: E402
from services import trade_calendar as tc  # noqa: E402

CLOSED_27 = {"2027-01-01", "2027-02-05", "2027-02-08", "2027-02-09", "2027-02-10", "2027-02-11", "2027-02-12", "2027-06-09"}


def _days(a: str, b: str, closed=frozenset()):
    d, e = date.fromisoformat(a), date.fromisoformat(b)
    while d <= e:
        yield d.isoformat(), int(d.weekday() < 5 and d.isoformat() not in closed)
        d += timedelta(days=1)


@pytest.fixture
def conn(tmp_path, monkeypatch):
    c = sqlite3.connect(str(tmp_path / "t.db"))
    c.executescript(next(sql for v, sql in migrations.MIGRATIONS if v == 67))
    c.executescript("""
        CREATE TABLE trade_calendar (cal_date TEXT PRIMARY KEY, is_open INTEGER NOT NULL);
        CREATE TABLE stocks (id INTEGER PRIMARY KEY, code TEXT, name TEXT);
        INSERT INTO stocks VALUES (1,'600519','甲'),(2,'000001','乙'),(3,'000002','丙');
        CREATE TABLE portfolio_positions (stock_id INTEGER, shares INTEGER); INSERT INTO portfolio_positions VALUES (1,100),(3,0);
        CREATE TABLE stock_group_members (stock_id INTEGER); INSERT INTO stock_group_members VALUES (2);
        CREATE TABLE financial_calendar (stock_id, period_end_date, disclosure_date, source);
        CREATE TABLE stock_share_float (stock_id, ann_date, float_date, float_ratio, holder_name, share_type);
        CREATE TABLE stock_ex_rights (stock_id, ex_date, cash_div, bonus_ratio, transfer_ratio);
    """)
    days = list(_days("2026-12-01", "2027-12-31", CLOSED_27))
    c.executemany("INSERT INTO trade_calendar VALUES (?,?)", days)
    c.commit()
    monkeypatch.setattr(tc, "_open_dates", {d for d, o in days if o})
    return c


def _row(d, t, country, event, value=None, pre=None, fore=None):
    return {"date": d, "time": t, "country": country, "event": event, "value": value, "pre_value": pre, "fore_value": fore}


def test_number():
    assert [ec.number(x) for x in ("-6K", "1,150.0B", "3.7%", "7.739M", "55.4", None, "n/a")] == [-6000, 1.15e12, 3.7, 7739000, 55.4, None, None]
    assert ec.show(-6000, "人") == "-0.6 万" and ec.show(1.15e12, "元") == "1.15 万亿" and ec.show(-1e11, "元") == "-1,000 亿"
    assert ec.show(3.0, "%") == "3.0%" and ec.show(49.4, "") == "49.4" and ec.show(None, "%") is None


def test_parse_local_date_dst_and_whitelist():
    rows = ec.parse_rows([
        _row("20261210", "03:00", "美国", "美联储利率决议", "4.25%", "4.00%", "4.25%"),            # 北京 12-10 凌晨 = 美东 12-09 14:00(冬令时)
        _row("20270617", "02:00", "美国", "美联储利率决议"),                                    # 夏令时
        _row("20270108", "21:30", "美国", "美国季调后非农就业人口变动(十二月)", None, "-6K"),
        _row("20270108", "21:30", "美国", "美国私营企业非农就业人数变动(十二月)", None, "6K"),        # 不在白名单
        _row("20261218", "07:30", "日本", "美国未季调CPI年率(%)(年度)(十一月)", "2.5%"),           # 数据源把日本的数标成美国:国家对不上不收
        _row("20261209", "09:30", "中国", "中国CPI年率(%)(年度)(十一月)", "0.6%", "0.7%", "0.6%"),
    ])
    got = {(r["key"], r["local_date"]): r for r in rows}
    assert set(got) == {("us_fomc", "2026-12-09"), ("us_fomc", "2027-06-16"), ("us_nfp", "2027-01-08"), ("cn_cpi", "2026-12-09")}
    assert got[("us_fomc", "2026-12-09")]["time_utc"] == "2026-12-09T19:00:00Z" == ec._utc("2026-12-09", 14, 0, "America/New_York")
    assert got[("us_nfp", "2027-01-08")]["period"] == "十二月" and got[("cn_cpi", "2026-12-09")]["forecast"] == 0.6


def test_lpr_two_tenors():
    two = [_row("20261221", "09:00", "中国", "中国央行贷款市场报价利率(LPR)(十二月)", "3.50%", "3.50%"), _row("20261221", "09:00", "中国", "中国央行贷款市场报价利率(LPR)", "3.00%", "3.00%")]
    got = {r["key"]: r["actual"] for r in ec.parse_rows(two)}
    assert got == {"cn_lpr1": 3.0, "cn_lpr5": 3.5} and ec.parse_rows(two[:1]) == []


def test_write_keeps_values_and_drops_rescheduled(conn):
    today = date(2027, 1, 4)
    nfp = lambda d, v=None, f=None: ec.parse_rows([_row(d, "21:30", "美国", "美国季调后非农就业人口变动(十二月)", v, "-6K", f)])  # noqa: E731
    ec.write_events(conn, nfp("20270108", None, "50K"), set(), today)
    ec.write_events(conn, nfp("20270108"), set(), today)  # 空值不盖掉预期值
    assert conn.execute("SELECT forecast FROM macro_events").fetchone()[0] == 50000
    ec.write_events(conn, [], {"2027-01-08"}, today)  # 前后一天没取全:不删
    assert conn.execute("SELECT COUNT(*) FROM macro_events").fetchone()[0] == 1
    r = ec.write_events(conn, nfp("20270115"), {"2027-01-07", "2027-01-08", "2027-01-09"}, today)  # 改期
    assert r["removed"] == 1 and conn.execute("SELECT local_date FROM macro_events").fetchall() == [("2027-01-15",)]


def test_agenda_merges_official_and_synced(conn):
    ec.write_events(conn, ec.parse_rows([_row("20270128", "03:00", "美国", "美联储利率决议", "4.50%", "4.25%", "4.25%")]), set(), date(2027, 1, 4))
    a = ec.agenda(conn, "2027-01-01", "2027-02-28", "2027-01-04")
    fomc = [e for e in a["events"] if e["title"] == "美联储利率决议"]
    assert len(fomc) == 1 and fomc[0]["values"] == {"actual": "4.5%", "previous": "4.25%", "forecast": "4.25%", "vs": 1} and fomc[0]["url"]
    by = {e["title"]: e for e in a["events"]}
    assert by["A 股春节休市"]["date"] == "2027-02-05" and by["A 股春节休市"]["end"] == "2027-02-14" and by["A 股春节休市"]["note"] == "少开 6 个交易日"
    assert by["LPR 报价"]["by_rule"] and [e["date"] for e in a["events"] if e["title"] == "LPR 报价"] == ["2027-01-20", "2027-02-22"]
    assert ec.agenda(conn, "2027-02-08", "2027-02-10", "2027-01-04")["events"][0]["title"] == "A 股春节休市"  # 从长假中间看也有


def test_same_period_listed_twice(conn):
    ec.write_events(conn, ec.parse_rows([_row(d, "23:00", "美国", "美国ISM非制造业PMI(十二月)", None, "55.8") for d in ("20270106", "20270107")]), set(), date(2027, 1, 4))
    got = [e for e in ec.agenda(conn, "2027-01-01", "2027-01-31", "2027-01-04")["events"] if "ISM" in e["title"]]
    assert [e["date"] for e in got] == ["2027-01-06"] and got[0]["note"] == "十二月数据，数据源也列了 1 月 7 日"
    m2 = [_row("20261211", "20:00", "中国", "中国M2货币供应年率(%)(年度)(十一月)", None, "7.1%", "7.1%"), _row("20261212", "16:00", "中国", "中国M2货币供应年率(%)(年度)(十一月)"),
          _row("20261214", "16:00", "中国", "中国M2货币供应年率(%)(年度)(十一月)", "7.1%", "7.1%", "7.1%")]
    ec.write_events(conn, ec.parse_rows(m2), set(), date(2026, 12, 14))
    got = lambda a, b: [e["date"] for e in ec.agenda(conn, a, b, "2026-12-14")["events"] if "M2" in e["title"]]  # noqa: E731
    assert got("2026-12-01", "2026-12-31") == ["2026-12-14"] and got("2026-12-01", "2026-12-12") == []  # 占位行去掉,范围边上也一样


def test_expiry_rolls_on_holidays(conn):
    got = {(e["title"], e["date"]) for e in ec.agenda(conn, "2027-06-01", "2027-06-30", "2027-01-04")["events"] if e["kind"] == "expiry"}
    assert ("美股期权期货集中到期", "2027-06-17") in got  # 06-18 纽交所休市,提前一天
    assert ("股指期货和股指期权交割", "2027-06-18") in got and ("沪深 300 等指数换成分股", "2027-06-14") in got


def test_company_events_only_mine(conn):
    conn.executemany("INSERT INTO financial_calendar VALUES (?,?,?,?)", [(1, "2026-12-31", "2027-03-20", "tushare"), (2, "2026-12-31", "2027-04-30", "projected_statutory"), (3, "2026-12-31", "2027-03-20", "tushare")])
    conn.executemany("INSERT INTO stock_share_float VALUES (?,?,?,?,?,?)", [
        (1, "2027-03-01", "2027-03-10", 59.5, "股东A", "x"), (1, "2024-01-01", "2027-03-10", 59.5, "股东A", "x"), (1, "2027-03-01", "2027-03-10", 13.0, "股东B", "x"), (2, "2027-03-01", "2027-03-11", 0.2, "c", "x")])
    conn.execute("INSERT INTO stock_ex_rights VALUES (2,'2027-03-12',0.5,0,4)")
    ev = {(e["title"], e["date"]): e for e in ec.agenda(conn, "2027-03-01", "2027-04-30", "2027-01-04")["events"] if e["kind"] == "company"}
    assert set(ev) == {("甲披露年报", "2027-03-20"), ("乙披露年报", "2027-04-30"), ("甲限售股解禁", "2027-03-10"), ("乙除权除息", "2027-03-12")}
    assert ev[("甲限售股解禁", "2027-03-10")]["note"] == "占总股本 72.5%" and ev[("甲披露年报", "2027-03-20")]["held"]
    assert ev[("乙披露年报", "2027-04-30")]["by_rule"] and ev[("乙除权除息", "2027-03-12")]["note"] == "每 10 股派 5 元，送转 4 股"


def test_calendar_exhausted_falls_back_and_refreshes(tmp_path, monkeypatch):
    db = str(tmp_path / "c.db")
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE trade_calendar (cal_date TEXT PRIMARY KEY, is_open INTEGER NOT NULL)")
    c.executemany("INSERT INTO trade_calendar VALUES (?,?)", list(_days("2026-12-01", "2026-12-31")))
    c.commit()
    monkeypatch.setattr(tc.config, "DB_PATH", db)
    monkeypatch.setattr(tc, "_open_dates", None)
    monkeypatch.setattr(tc, "_reloaded_at", 0.0)
    assert tc.is_trading_day(date(2027, 1, 4)) and not tc.is_trading_day(date(2027, 1, 3))   # 以前:每一天都是休市
    assert tc.next_trading_day(date(2026, 12, 31)) == date(2027, 1, 1)                        # 没补之前不认节假日
    calls = []
    fetch = lambda a, b: calls.append((a, b)) or list(_days("2027-01-01", "2027-12-31", CLOSED_27))  # noqa: E731
    assert tc.refresh_if_short(c, date(2026, 10, 1), fetch) == "" and not calls                 # 还早,不取
    assert "2027-12-31" in tc.refresh_if_short(c, date(2026, 12, 25), fetch) and calls == [("20270101", "20271231")]
    assert tc.next_trading_day(date(2026, 12, 31)) == date(2027, 1, 4)
    assert tc.refresh_if_short(c, date(2026, 12, 26), fetch) == ""
    assert "还没公布" in tc.refresh_if_short(c, date(2027, 11, 15), lambda a, b: [])


def test_running_process_picks_up_new_year(tmp_path, monkeypatch):
    """子进程补了日历,主进程的缓存还是旧的:问到新一年时自动重读。"""
    db = str(tmp_path / "c.db")
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE trade_calendar (cal_date TEXT PRIMARY KEY, is_open INTEGER NOT NULL)")
    c.executemany("INSERT INTO trade_calendar VALUES (?,?)", list(_days("2026-12-01", "2027-12-31", CLOSED_27)))
    c.commit()
    monkeypatch.setattr(tc.config, "DB_PATH", db)
    monkeypatch.setattr(tc, "_open_dates", {"2026-12-30", "2026-12-31"})
    monkeypatch.setattr(tc, "_reloaded_at", 0.0)
    assert not tc.is_trading_day(date(2027, 2, 8)) and tc.is_trading_day(date(2027, 2, 15))
    assert tc.trading_days_back("2027-01-05", 3) == ["2026-12-31", "2027-01-04", "2027-01-05"]
