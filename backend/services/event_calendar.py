"""统一事件日历(D18 第一版,2026-12-25)。

五类:宏观数据 macro、央行 bank、休市 market、交割 / 调样 expiry、公司 company。
- 宏观数据:Tushare 财经日历(eco_cal)每天同步到 macro_events,只收 INDICATORS 里的;提前约三周能看到,带预期值和前值
- 央行会议、美国 GDP / PCE、纽交所休市:services/official_schedule(官网抄录),更远也有;和 macro_events 同一天的合并成一条
- A 股休市、交割日、LPR、指数调样:从交易日历按规则算,标"按规则推算"
- 公司:持仓和自选分组里的股票,查 financial_calendar / stock_share_float / stock_ex_rights / 预告快报

时间:有时刻的事件存 UTC,另给所在市场的时区;只有日期的事件不换算时区(避免跨天错位)。
"""
from __future__ import annotations

import re
import sqlite3
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from services import official_schedule as off

CN, UTC = ZoneInfo("Asia/Shanghai"), timezone.utc
TZ = {"中国": "Asia/Shanghai", "美国": "America/New_York", "欧元区": "Europe/Berlin", "日本": "Asia/Tokyo"}
AHEAD_DAYS, BACK_DAYS, FIRST_BACK_DAYS = 24, 4, 60  # 第一次同步(表是空的)多往前取
FULL_PAGE = 100  # eco_cal 一次最多返回 100 行,满了就按国家分开取
UNLOCK_MIN_PCT = 1.0
SAME_DAYS = 5

# key: (国家, eco_cal 里去掉括号后的名称, 显示名, 重要程度 3 高 2 中 1 低, 单位)
INDICATORS: dict[str, tuple[str, str, str, int, str]] = {
    "us_nfp": ("美国", "美国季调后非农就业人口变动", "美国非农就业", 3, "人"),
    "us_unemp": ("美国", "美国失业率", "美国失业率", 2, "%"),
    "us_cpi": ("美国", "美国未季调CPI年率", "美国 CPI 同比", 3, "%"),
    "us_core_cpi": ("美国", "美国未季调核心CPI年率", "美国核心 CPI 同比", 2, "%"),
    "us_ppi": ("美国", "美国PPI年率", "美国 PPI 同比", 2, "%"),
    "us_pce": ("美国", "美国PCE物价指数年率", "美国 PCE 物价同比", 3, "%"),
    "us_gdp": ("美国", "美国实际GDP年化季率", "美国 GDP 环比折年", 3, "%"),
    "us_retail": ("美国", "美国零售销售月率", "美国零售销售环比", 2, "%"),
    "us_ism": ("美国", "美国ISM制造业PMI", "美国 ISM 制造业 PMI", 2, ""),
    "us_ism_svc": ("美国", "美国ISM非制造业PMI", "美国 ISM 服务业 PMI", 2, ""),
    "us_claims": ("美国", "美国初请失业金人数", "美国初请失业金", 1, "人"),
    "us_fomc": ("美国", "美联储利率决议", "美联储利率决议", 3, "%"),
    "cn_pmi": ("中国", "中国官方制造业PMI", "中国官方制造业 PMI", 3, ""),
    "cn_pmi_svc": ("中国", "中国官方非制造业PMI", "中国官方非制造业 PMI", 2, ""),
    "cn_caixin": ("中国", "中国财新制造业PMI", "财新制造业 PMI", 1, ""),
    "cn_cpi": ("中国", "中国CPI年率", "中国 CPI 同比", 3, "%"),
    "cn_ppi": ("中国", "中国PPI年率", "中国 PPI 同比", 2, "%"),
    "cn_export": ("中国", "中国出口年率-美元计价", "中国出口同比(美元)", 2, "%"),
    "cn_gdp": ("中国", "中国GDP年率", "中国 GDP 同比", 3, "%"),
    "cn_ip": ("中国", "中国规模以上工业增加值年率", "中国工业增加值同比", 3, "%"),
    "cn_retail": ("中国", "中国社会消费品零售总额年率", "中国社零同比", 2, "%"),
    "cn_fai": ("中国", "中国城镇固定资产投资年率-YTD", "中国固定资产投资累计同比", 2, "%"),
    "cn_m2": ("中国", "中国M2货币供应年率", "中国 M2 同比", 2, "%"),
    "cn_tsf": ("中国", "中国社会融资规模", "中国社会融资规模", 3, "元"),
    "cn_loan": ("中国", "中国新增人民币贷款", "中国新增人民币贷款", 2, "元"),
    "cn_lpr1": ("中国", "中国央行贷款市场报价利率", "LPR 1 年期", 3, "%"),
    "cn_lpr5": ("中国", "中国央行贷款市场报价利率", "LPR 5 年期以上", 3, "%"),
    "eu_cpi": ("欧元区", "欧元区CPI年率", "欧元区 CPI 同比", 1, "%"),
    "eu_ecb": ("欧元区", "欧洲央行利率决议", "欧洲央行利率决议", 3, "%"),
    "jp_boj": ("日本", "日本央行利率决议", "日本央行利率决议", 3, "%"),
}
BANK_KEYS = {"us_fomc", "eu_ecb", "jp_boj", "cn_lpr1", "cn_lpr5"}
_BY_NAME = {(c, n): k for k, (c, n, *_r) in INDICATORS.items() if k != "cn_lpr5"}
_PAREN = re.compile(r"[(（]([^()（）]*)[)）]")
_SCALE = {"K": 1e3, "M": 1e6, "B": 1e9, "T": 1e12}


# ── 同步 ────────────────────────────────────────────────────────────────


def number(text) -> float | None:
    """'-6K' → -6000,'1,150.0B' → 1.15e12,'3.7%' → 3.7;空值 / 认不出 → None。"""
    m = re.fullmatch(r"([+-]?[\d,]*\.?\d+)\s*([KMBT%]?)", str(text or "").strip())
    if not m:
        return None
    return round(float(m[1].replace(",", "")) * _SCALE.get(m[2], 1.0), 6)


def parse_rows(rows: list[dict]) -> list[dict]:
    """eco_cal 的行(北京时间)→ macro_events 的行。只收白名单;同名两行 LPR 按数值分 1 年 / 5 年(5 年期从来不低于 1 年期)。"""
    out: dict[tuple[str, str], dict] = {}
    lpr: dict[str, list[dict]] = {}
    for r in rows:
        name = str(r.get("event") or "")
        key = _BY_NAME.get((r.get("country"), _PAREN.sub("", _PAREN.sub("", name)).strip()))
        d, t = str(r.get("date") or ""), str(r.get("time") or "").strip()
        if not key or not re.fullmatch(r"\d{8}", d):
            continue
        bj = datetime.strptime(d, "%Y%m%d").replace(tzinfo=CN)
        timed = bool(re.fullmatch(r"\d{1,2}:\d{2}", t))
        if timed:
            bj = bj.replace(hour=int(t.split(":")[0]), minute=int(t.split(":")[1]))
        local = bj.astimezone(ZoneInfo(TZ[INDICATORS[key][0]])).date().isoformat() if timed else bj.date().isoformat()
        period = next((p for p in reversed(_PAREN.findall(name)) if re.search(r"月$|季度$", p)), None)
        row = {"key": key, "local_date": local, "time_utc": bj.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ") if timed else None,
               "period": period, "actual": number(r.get("value")), "previous": number(r.get("pre_value")), "forecast": number(r.get("fore_value"))}
        if key == "cn_lpr1":
            lpr.setdefault(local, []).append(row)
            continue
        old = out.get((key, local))
        if old is None or (old["actual"] is None and row["actual"] is not None):
            out[(key, local)] = row
    for local, two in lpr.items():
        level = lambda x: next((v for v in (x["actual"], x["previous"], x["forecast"]) if v is not None), 0.0)  # noqa: E731
        two = sorted(two, key=level)
        if len(two) == 2:  # 只有一行时分不清是哪一档,不猜
            for k, row in zip(("cn_lpr1", "cn_lpr5"), two):
                out[(k, local)] = {**row, "key": k}
    return list(out.values())


def fetch_eco(start: date, end: date) -> tuple[list[dict], set[str]]:
    """逐日取 eco_cal。返回 (行, 取成功的北京日期)。"""
    from services.tushare_adapter import _pro, _throttle

    pro, rows, days = _pro(), [], set()
    d = start
    while d <= end:
        ymd = d.strftime("%Y%m%d")
        try:
            _throttle()
            df = pro.eco_cal(date=ymd)
            part = [] if df is None else df.to_dict("records")
            if len(part) >= FULL_PAGE:  # 被截断
                part = []
                for c in TZ:
                    _throttle()
                    x = pro.eco_cal(date=ymd, country=c)
                    part += [] if x is None else x.to_dict("records")
            rows += part
            days.add(d.isoformat())
        except Exception:  # 某天取失败:这天不更新也不清理,其余照常
            pass
        d += timedelta(days=1)
    return rows, days


def write_events(conn: sqlite3.Connection, rows: list[dict], fetched: set[str], today: date) -> dict:
    """UPSERT;已有的实际值 / 预期值不会被空值盖掉。改期:以后的、这次没再出现、当天及前后一天都取成功的行删掉。"""
    conn.executemany(
        """INSERT INTO macro_events (key, local_date, time_utc, period, actual, previous, forecast, source)
           VALUES (:key,:local_date,:time_utc,:period,:actual,:previous,:forecast,'tushare')
           ON CONFLICT(key, local_date) DO UPDATE SET time_utc=COALESCE(excluded.time_utc, time_utc), period=COALESCE(excluded.period, period),
             actual=COALESCE(excluded.actual, actual), previous=COALESCE(excluded.previous, previous),
             forecast=COALESCE(excluded.forecast, forecast), updated_at=datetime('now')""", rows)
    seen = {(r["key"], r["local_date"]) for r in rows}
    gone = []
    for k, d in conn.execute("SELECT key, local_date FROM macro_events WHERE local_date>? AND actual IS NULL", (today.isoformat(),)).fetchall():
        near = {(date.fromisoformat(d) + timedelta(days=i)).isoformat() for i in (-1, 0, 1)}
        if (k, d) not in seen and near <= fetched:
            gone.append((k, d))
    conn.executemany("DELETE FROM macro_events WHERE key=? AND local_date=?", gone)
    conn.commit()
    return {"rows": len(rows), "removed": len(gone)}


def run_daily(today: str | None = None) -> str:
    """每日任务:交易日历快用完就补下一年;同步前 4 天到后 24 天的宏观日程(约 30 次请求,第一次约 85 次,取数时不占写锁)。"""
    from db_util import connect_db
    from services.trade_calendar import refresh_if_short

    d = date.fromisoformat(today[:10]) if today else datetime.now(CN).date()
    conn = connect_db(write=True)
    try:
        cal = refresh_if_short(conn, d)
        empty = conn.execute("SELECT 1 FROM macro_events LIMIT 1").fetchone() is None
        a, b = d - timedelta(days=FIRST_BACK_DAYS if empty else BACK_DAYS), d + timedelta(days=AHEAD_DAYS)
        raw, days = fetch_eco(a, b)
        if not days:
            raise RuntimeError("财经日历一天都没取到")
        r = write_events(conn, parse_rows(raw), days, d)
    finally:
        conn.close()
    miss = (b - a).days + 1 - len(days)
    return "，".join(x for x in (cal, f"宏观日程 {r['rows']} 条", f"{miss} 天没取到" if miss else "") if x)


# ── 读取 ────────────────────────────────────────────────────────────────


def show(v: float | None, unit: str) -> str | None:
    """数值 → 中文写法:人用万,元用亿 / 万亿,百分数带 %。"""
    if v is None:
        return None
    if unit == "人":
        return f"{v / 1e4:,.1f} 万"
    if unit == "元":
        return f"{v / 1e12:,.2f} 万亿" if abs(v) >= 1e12 else f"{v / 1e8:,.0f} 亿"
    t = f"{v:.2f}".rstrip("0").rstrip(".")
    return f"{t if '.' in t else t + '.0'}{unit}"


def _utc(day: str, hour: int, minute: int, tz: str) -> str:
    d = date.fromisoformat(day)
    return datetime(d.year, d.month, d.day, hour, minute, tzinfo=ZoneInfo(tz)).astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _ev(day: str, kind: str, title: str, level: int, **kw) -> dict:
    return {"date": day, "end": None, "time_utc": None, "tz": TZ["中国"], "kind": kind, "title": title, "level": level, "note": None,
            "values": None, "by_rule": False, "source": None, "url": None, "code": None, "held": False, **kw}


def nth_weekday(y: int, m: int, weekday: int, n: int) -> date:
    first = date(y, m, 1)
    return first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * (n - 1))


def _official(start: str, end: str) -> dict[tuple[str, str], dict]:
    ny, out = TZ["美国"], {}
    fed = {"tz": ny, "source": "美联储官网", "url": off.URLS["fomc"]}
    for x in off.FOMC:
        d, sep = x[:10], x.endswith("*")
        out[("us_fomc", d)] = _ev(d, "bank", "美联储利率决议", 3, time_utc=_utc(d, 14, 0, ny), note="同时公布经济预测和点阵图" if sep else off.FOMC_NOTES.get(d), **fed)
        m = (date.fromisoformat(d) + timedelta(days=off.FOMC_MINUTES_AFTER_DAYS)).isoformat()
        out[("fomc_min", m)] = _ev(m, "bank", "美联储会议纪要", 2, time_utc=_utc(m, 14, 0, ny), note=f"{int(d[5:7])} 月会议的纪要，按会后三周推算", by_rule=True, **fed)
    for d in off.ECB:
        out[("eu_ecb", d)] = _ev(d, "bank", "欧洲央行利率决议", 3, tz=TZ["欧元区"], time_utc=_utc(d, 14, 15, TZ["欧元区"]), source="欧洲央行官网", url=off.URLS["ecb"])
    for d in off.BOJ:
        out[("jp_boj", d)] = _ev(d, "bank", "日本央行利率决议", 3, tz=TZ["日本"], note="公布时刻不固定，一般在东京中午前后", source="日本央行官网", url=off.URLS["boj"])
    for d, kind in off.BEA_GDP_PCE.items():
        base = {"tz": ny, "time_utc": _utc(d, 8, 30, ny), "source": "美国经济分析局官网", "url": off.URLS["bea"]}
        out[("us_gdp", d)] = _ev(d, "macro", "美国 GDP 环比折年", 3, note=kind, **base)
        out[("us_pce", d)] = _ev(d, "macro", "美国 PCE 物价同比", 3, **base)
    return {k: v for k, v in out.items() if start <= k[1] <= end}


def _shift(day: str, n: int) -> str:
    return (date.fromisoformat(day) + timedelta(days=n)).isoformat()


def _placeholders(rows) -> tuple[set, dict]:
    """数据源常给同一期数据多列一两天(没有公布值的占位行)。同一指标前后 SAME_DAYS 天内:有公布值的留下、占位的去掉;
    都没公布的只留最早那天,另一天写进备注。返回 (要去掉的 (key, 日期), {(key, 日期): 另一天})。"""
    by: dict[str, list] = {}
    for r in rows:
        by.setdefault(r[0], []).append((r[1], r[4] is not None))
    drop, also = set(), {}
    for key, ds in by.items():
        ds.sort()
        for d, done in ds:
            if done:
                continue
            near = [(x, ok) for x, ok in ds if x != d and _shift(d, -SAME_DAYS) <= x <= _shift(d, SAME_DAYS)]
            if any(ok for _x, ok in near):
                drop.add((key, d))
            else:
                first = next((x for x, _ok in near if x < d), None)
                if first:
                    drop.add((key, d))
                    also.setdefault((key, first), d)
    return drop, also


def _macro(conn, start: str, end: str, today: str) -> list[dict]:
    evs = _official(start, end)
    try:
        rows = conn.execute("SELECT key, local_date, time_utc, period, actual, previous, forecast FROM macro_events WHERE local_date BETWEEN ? AND ?",
                            (_shift(start, -SAME_DAYS), _shift(end, SAME_DAYS))).fetchall()
    except sqlite3.OperationalError:  # 表还没建
        rows = []
    known = {r[1] for r in rows if r[0] == "cn_lpr1"}
    drop, also = _placeholders(rows)
    for key, d, t, period, act, prev, fore in rows:
        if key not in INDICATORS or (key, d) in drop or not start <= d <= end:
            continue
        other = also.get((key, d))
        country, _n, title, level, unit = INDICATORS[key]
        base = evs.get((key, d)) or _ev(d, "bank" if key in BANK_KEYS else "macro", title, level, tz=TZ[country], source="Tushare 财经日历")
        evs[(key, d)] = {**base, "time_utc": t or base["time_utc"],
                         "note": "，".join(x for x in (period and f"{period}数据", base["note"], other and f"数据源也列了 {int(other[5:7])} 月 {int(other[8:])} 日",
                                                 act is None and d < today and "数据源没给公布值") if x) or None,
                         "values": {"actual": show(act, unit), "previous": show(prev, unit), "forecast": show(fore, unit),
                                    "vs": None if act is None or fore is None else (act > fore) - (act < fore)}}
    from services.trade_calendar import is_trading_day

    for y, m in _months(start, end):  # LPR:每月 20 日,遇节假日顺延;有同步数据的月份不重复
        d = date(y, m, 20)
        while not is_trading_day(d):
            d += timedelta(days=1)
        iso = d.isoformat()
        if start <= iso <= end and not any(k[:7] == iso[:7] for k in known):
            evs[("lpr", iso)] = _ev(iso, "bank", "LPR 报价", 3, time_utc=_utc(iso, 9, 0, TZ["中国"]), note="每月 20 日，遇休市顺延", by_rule=True)
    return list(evs.values())


def _months(start: str, end: str) -> list[tuple[int, int]]:
    y, m = int(start[:4]), int(start[5:7])
    out = []
    while f"{y}-{m:02d}" <= end[:7]:
        out.append((y, m))
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


_CN_HOLIDAY = {1: "元旦", 2: "春节", 4: "清明", 5: "劳动节", 6: "端午", 9: "中秋", 10: "国庆"}


def _closures(conn, start: str, end: str) -> list[dict]:
    out, run = [], []
    lo = (date.fromisoformat(start) - timedelta(days=14)).isoformat()  # 往前多看两周:正好在长假中间也要显示
    hi = (date.fromisoformat(end) + timedelta(days=14)).isoformat()
    rows = conn.execute("SELECT cal_date, is_open FROM trade_calendar WHERE cal_date BETWEEN ? AND ? ORDER BY cal_date", (lo, hi)).fetchall()

    def flush():
        work = [d for d in run if date.fromisoformat(d).weekday() < 5]
        if work and run[0] <= end and run[-1] >= start:
            m = int(work[0][5:7])
            name = "春节" if m == 1 and work[0][8:] > "10" else _CN_HOLIDAY.get(m, "")
            out.append(_ev(work[0], "market", f"A 股{name}休市", 3 if len(work) >= 3 else 2, end=run[-1] if run[-1] != work[0] else None,
                           note=f"少开 {len(work)} 个交易日", source="上交所交易日历"))
    for d, is_open in rows:
        if is_open:
            flush()
            run = []
        else:
            run.append(d)
    flush()
    us = {"tz": TZ["美国"], "source": "纽交所官网", "url": off.URLS["nyse"]}
    out += [_ev(d, "market", f"美股{n}休市", 2, **us) for d, n in off.NYSE_HOLIDAYS.items() if start <= d <= end]
    out += [_ev(d, "market", "美股提前收盘", 1, time_utc=_utc(d, 13, 0, TZ["美国"]), note="当地 13:00 收盘", **us) for d in off.NYSE_EARLY_CLOSE if start <= d <= end]
    return out


def _expiries(start: str, end: str) -> list[dict]:
    from services.trade_calendar import is_trading_day

    def roll(d: date) -> str:
        while not is_trading_day(d):
            d += timedelta(days=1)
        return d.isoformat()

    out = []
    for y, m in _months(start, end):
        out.append(_ev(roll(nth_weekday(y, m, 4, 3)), "expiry", "股指期货和股指期权交割", 2, by_rule=True, note="每月第三个周五，遇休市顺延"))
        out.append(_ev(roll(nth_weekday(y, m, 2, 4)), "expiry", "A 股 ETF 期权到期", 1, by_rule=True, note="每月第四个周三，遇休市顺延"))
        us = nth_weekday(y, m, 4, 3)
        if us.isoformat() in off.NYSE_HOLIDAYS:
            us -= timedelta(days=1)
        quarter = m % 3 == 0
        out.append(_ev(us.isoformat(), "expiry", "美股期权期货集中到期" if quarter else "美股月度期权到期", 2 if quarter else 1, tz=TZ["美国"], by_rule=True,
                       note="每月第三个周五" + ("，季末月股指期货同一天到期" if quarter else "")))
        if m in (6, 12):
            out.append(_ev(roll(nth_weekday(y, m, 4, 2) + timedelta(days=1)), "expiry", "沪深 300 等指数换成分股", 2, by_rule=True, note="6 月和 12 月第二个周五的下一个交易日生效"))
    return [e for e in out if start <= e["date"] <= end]


def my_stocks(conn) -> dict[int, dict]:
    """模拟盘持仓 + 自选分组里的股票。"""
    out: dict[int, dict] = {}
    for sql, held in (("SELECT DISTINCT stock_id FROM portfolio_positions WHERE shares>0", True), ("SELECT DISTINCT stock_id FROM stock_group_members", False)):
        try:
            for (sid,) in conn.execute(sql).fetchall():
                out.setdefault(sid, {"held": held})
        except sqlite3.OperationalError:
            pass
    if out:
        for sid, code, name in conn.execute(f"SELECT id, code, name FROM stocks WHERE id IN ({','.join('?' * len(out))})", list(out)).fetchall():
            out[sid].update(code=code, name=name)
    return {k: v for k, v in out.items() if v.get("code")}


_REPORT = {"03": "一季报", "06": "半年报", "09": "三季报", "12": "年报"}


def _company(conn, start: str, end: str, today: str) -> list[dict]:
    mine = my_stocks(conn)
    if not mine:
        return []
    ph, ids = ",".join("?" * len(mine)), list(mine)
    out: list[dict] = []

    def add(sid, day, what, level, **kw):
        s = mine[sid]
        out.append(_ev(day[:10], "company", f"{s['name']}{what}", level, code=s["code"], held=s["held"], **kw))

    def query(sql):
        try:
            return conn.execute(sql.format(ph=ph), [*ids, start, end]).fetchall()
        except sqlite3.OperationalError:
            return []

    for sid, pe, d, src in query("SELECT stock_id, period_end_date, disclosure_date, source FROM financial_calendar WHERE stock_id IN ({ph}) AND disclosure_date BETWEEN ? AND ?"):
        guess = str(src).startswith("projected") and d >= today
        add(sid, d, f"披露{_REPORT.get(pe[5:7], '财报')}", 2, by_rule=guess, note="还没预约，按最晚期限" if guess else None, source="交易所披露预约")
    # 同一批解禁会在不同公告里重复出现:按股东取最大的一条再相加
    for sid, d, pct in query("""SELECT stock_id, float_date, SUM(r) FROM (SELECT stock_id, float_date, holder_name, share_type, MAX(float_ratio) r FROM stock_share_float
                                WHERE stock_id IN ({ph}) AND float_date BETWEEN ? AND ? GROUP BY 1,2,3,4) GROUP BY 1,2"""):
        if (pct or 0) >= UNLOCK_MIN_PCT:
            add(sid, d, "限售股解禁", 3 if pct >= 10 else 2, note=f"占总股本 {min(pct, 100):.1f}%", source="Tushare 解禁表")
    for sid, d, cash, bonus, transfer in query("SELECT stock_id, ex_date, cash_div, bonus_ratio, transfer_ratio FROM stock_ex_rights WHERE stock_id IN ({ph}) AND ex_date BETWEEN ? AND ?"):
        parts = [f"每 10 股派 {cash * 10:g} 元" if cash else "", f"送转 {(bonus or 0) + (transfer or 0):g} 股" if (bonus or 0) + (transfer or 0) else ""]
        add(sid, d, "除权除息", 1, note="，".join(p for p in parts if p) or None, source="Tushare 分红表")
    for table, what in (("earnings_forecast", "发业绩预告"), ("earnings_express", "发业绩快报")):
        for sid, d in query(f"SELECT DISTINCT stock_id, ann_date FROM {table} WHERE stock_id IN ({{ph}}) AND ann_date BETWEEN ? AND ?"):
            add(sid, d, what, 2, source="Tushare 业绩预告 / 快报")
    return out


def agenda(conn: sqlite3.Connection, start: str, end: str, today: str | None = None) -> dict:
    today = today or datetime.now(CN).date().isoformat()
    evs = _macro(conn, start, end, today) + _closures(conn, start, end) + _expiries(start, end) + _company(conn, start, end, today)
    evs.sort(key=lambda e: (e["date"], e["time_utc"] or "", -e["level"], e["title"]))
    try:
        synced = conn.execute("SELECT MAX(updated_at), MAX(local_date) FROM macro_events").fetchone()
    except sqlite3.OperationalError:
        synced = (None, None)
    return {"today": today, "start": start, "end": end, "events": evs, "macro_until": synced[1], "macro_synced": synced[0], "official_checked": off.CHECKED}

