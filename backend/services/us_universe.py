"""美股研究池(D1):标普 500 历史成分 → 按"同一家公司"归并的股票(instrument)。

成分来源是 fja05680/sp500 固定版本(每次成分变动一行,止于 2026-08-18),它按当时的代码记录。
同一家公司换代码(BK → BNY)在里面是两段;同一个代码先后属于两家公司(老 DOW / 新 DOW)却可能是一段。
这里用两张人工核对过的表把成分区间映射到公司:

- IDENTITY_RULES:某代码在某日期之前属于另一家公司(代码被复用)→ 指定 instrument
- RENAMES:同一家公司换代码,历史并到最新代码名下(含调出标普后才改名的,如 GPS → GAP)

instrument 一般就是公司最新的代码;带 "@" 的是代码已被别家复用的历史公司(如 FOXA@21CF),
价格只能来自同名原始文件,通常没有。

核对依据(2026-12-03):fja 同一行"调出旧代码 + 调入新代码"、Wikipedia "Historical components of the
S&P 500" 变动表、yfinance 新代码的历史起点和价格连续性(如 DD 2017-08-31 → 09-01 连续,说明
yfinance 的 DD 2017 年前是陶氏化学一支,不是老杜邦)。合并成立新控股公司的(MYL → VTRS、WRK → SW)
不算改名,旧公司到退市为止;只有 1:1 换股且旧代码完全没有数据时才并(HFC → DINO)。
"""
from __future__ import annotations

from datetime import date, timedelta
from typing import Optional

import pandas as pd

FJA_LAST = "2026-08-18"
SINCE = "2016-01-01"

# 公司分拆日的记录错误(DHR / XRX / VTR 来自 yfinance,K / HBI 来自 Tiingo)(2026-12-25 按前后收盘价推算,没有对公司公告:看了同一天既有拆股又有分红的 5 次、
# 只有拆股但当天相对大盘涨跌超过 8% 的 10 次)。后一类里 DD 2019-06-03(+18%)、AIV 2020-12-15(+16%)、HPQ 2015-11-02(+13%)说不清对错,没改。
# 前四次把分拆同时记成拆股和分红,同一件事算了两遍,后复权价凭空多涨;VTR 的分拆比例记反了。原始价没错,只改复权因子用的两列。
# DXC 2015-11-30 同一天也两样都有,但那笔 10.5 美元特别分红是真的,不改。(股票, 日期, 列, 改成)
EVENT_FIXES: list[tuple[str, str, str, float]] = [
    ("DHR", "2016-07-05", "dividend", 0.0),        # 分拆 Fortive:原来当天 +61%,改后 +3.6%
    ("XRX", "2017-01-03", "dividend", 0.0),        # 分拆 Conduent:+38% → +20%
    ("K", "2023-10-02", "dividend", 0.0),          # 分拆 WK Kellogg:+0.6% → −6.0%
    ("HBI", "2015-03-04", "dividend", 0.0),        # 1 拆 4 当天的分红金额不对:+11.5% → +1.0%
    ("VTR", "2015-08-18", "split", 1 / 0.8757),    # 分拆 CCP:−24% → 约 0
]

# (旧代码, 新代码, 新代码开始使用日)。日期取 fja 里新代码第一次出现的那一行,调出后才改名的取实际改名日。
RENAMES: list[tuple[str, str, str]] = [
    ("DOW", "DWDP", "2017-09-01"),   # 陶氏化学 → 陶氏杜邦(yfinance DD 的 2017 年前历史就是这一支)
    ("DWDP", "DD", "2019-06-03"),    # 陶氏杜邦分拆陶氏、科迪华后改名杜邦
    ("KORS", "CPRI", "2019-01-02"),
    ("HRS", "LHX", "2019-06-01"),    # Harris 收购 L3 后改名 L3Harris
    ("TMK", "GL", "2019-08-08"),
    ("BHGE", "BKR", "2019-10-18"),
    ("HCP", "PEAK", "2019-11-05"),
    ("PEAK", "DOC", "2024-03-04"),
    ("SYMC", "NLOK", "2019-11-05"),
    ("NLOK", "GEN", "2022-11-08"),
    ("BBT", "TFC", "2019-12-09"),    # BB&T 合并 SunTrust 后改名 Truist;现在的 BBT 是另一家(Beacon,原 Berkshire Hills)
    ("CBS", "VIAC", "2019-12-05"),   # CBS 吸收合并维亚康姆后改名
    ("VIAC", "PARA", "2022-02-17"),
    ("PARA", "PSKY", "2025-08-08"),  # 并入 Skydance,1:1 换股;yfinance SKYD 历史从 CBS 连续下来
    ("PSKY", "SKYD", "2026-09-01"),  # fja 之后改代码(Wikipedia 现成分表 SKYD 加入日沿用 1994)
    ("JEC", "J", "2019-12-10"),
    ("UTX", "RTX", "2020-04-03"),    # 联合技术吸收雷神后改名;CARR / OTIS 是分拆
    ("ARNC", "HWM", "2020-04-06"),   # 老 Arconic 改名 Howmet;之后的 ARNC 是分拆出来的新公司
    ("CTL", "LUMN", "2020-09-18"),
    ("LB", "BBWI", "2021-08-03"),
    ("COG", "CTRA", "2021-10-04"),
    ("WLTW", "WTW", "2022-01-10"),
    ("DISCA", "WBD", "2022-04-11"),  # Discovery 吸收华纳媒体后改名;DISCK 另算到退市
    ("BLL", "BALL", "2022-05-10"),
    ("FB", "META", "2022-06-09"),
    ("ANTM", "ELV", "2022-06-28"),
    ("PKI", "RVTY", "2023-05-16"),
    ("FISV", "FI", "2023-06-07"),
    ("FI", "FISV", "2025-11-11"),
    ("RE", "EG", "2023-07-10"),
    ("ABC", "COR", "2023-08-30"),
    ("CDAY", "DAY", "2024-02-01"),
    ("FLT", "CPAY", "2024-03-25"),
    ("MMC", "MRSH", "2026-01-14"),
    ("BK", "BNY", "2026-05-21"),
    # 调出标普后才改代码:新代码不在成分里,价格要另外下载(stage3_download_us.py --sets us_extra)
    ("WYND", "TNL", "2021-02-17"),
    ("HFC", "DINO", "2022-03-14"),   # 并入 HF Sinclair,1:1 换股;HFC 本身两边都没有数据
    ("ADS", "BFH", "2022-04-04"),
    ("FBHS", "FBIN", "2022-12-15"),
    ("GPS", "GAP", "2024-08-22"),
]

# (代码, 区间开始早于该日, instrument):该代码在这个日期之前属于另一家公司
IDENTITY_RULES: list[tuple[str, str, str]] = [
    ("DD", "2017-09-01", "DD@EIDP"),       # 老杜邦(E. I. du Pont),2017 年并入陶氏杜邦
    ("SNDK", "2017-01-01", "SNDK@2016"),   # 老闪迪(2016 被西部数据收购);2025 年起是分拆出来的新闪迪
    ("FOXA", "2019-03-19", "FOXA@21CF"),   # 21 世纪福克斯(2019 被迪士尼收购),之后 FOXA 是新福克斯
    ("FOX", "2019-03-19", "FOX@21CF"),
    ("IR", "2020-03-03", "TT"),            # 老英格索兰 plc 改名 Trane(TT);之后的 IR 是 Gardner Denver 改名
]

# "@" 历史公司另有数据代码:(instrument → 数据源里的代码)。21 世纪福克斯被迪士尼收购前改过代码
DATA_TICKERS: dict[str, list[str]] = {
    "FOXA@21CF": ["TFCFA"],
    "FOX@21CF": ["TFCF"],
}

# fja 固定版本之后的成分变动(Wikipedia "Historical components of the S&P 500",2026-12-03 抓取):
# (生效日, 调入, 调出)。改代码不在这里(见 RENAMES 的 PSKY → SKYD)。
# OKTA:变动表写 10-30,现成分表"加入日"写 11-04,取变动表。
POST_FJA_CHANGES: list[tuple[str, Optional[str], Optional[str]]] = [
    ("2026-09-21", "BE", "TAP"),
    ("2026-09-21", "P", "TTD"),
    ("2026-09-21", "ILMN", "BLDR"),
    ("2026-10-01", "VYLR", None),          # 科迪华分拆
    ("2026-10-06", "TWLO", "WBD"),
    ("2026-10-06", None, "CTVA"),
    ("2026-10-30", "OKTA", "KVUE"),
]


def _d(s: str) -> date:
    return date.fromisoformat(str(s)[:10])


def member_intervals(components: pd.DataFrame, since: str = SINCE) -> pd.DataFrame:
    """fja 每日成分表 → 每个代码的在册区间 [start, end](end 含当天;仍在册为 None)。

    fja 每次成分变动记一行:某代码在第 i 行出现、第 j 行消失,则在册 [第 i 行日期, 第 j 行日期 − 1 天]。
    (stage3_download_us.build_members 的 end 是"最后一个含它的行日期",会少算到下一次变动之间的日子。)
    """
    comp = components.copy()
    comp["date"] = pd.to_datetime(comp["date"]).dt.strftime("%Y-%m-%d")
    comp = comp.sort_values("date")
    rows, open_since, prev = [], {}, set()
    for d, s in zip(comp["date"], comp["tickers"]):
        cur = {t.strip() for t in str(s).split(",") if t.strip()}
        for t in cur - prev:
            open_since[t] = d
        for t in prev - cur:
            rows.append((t, open_since.pop(t), (_d(d) - timedelta(days=1)).isoformat()))
        prev = cur
    rows += [(t, s, None) for t, s in open_since.items()]
    m = pd.DataFrame(rows, columns=["ticker", "start", "end"])
    return m[m["end"].isna() | (m["end"] >= since)].sort_values(["ticker", "start"]).reset_index(drop=True)


def apply_post_fja(m: pd.DataFrame, changes=None) -> pd.DataFrame:
    changes = POST_FJA_CHANGES if changes is None else changes
    m = m.copy()
    add = []
    for d, a, r in changes:
        if r:
            hit = (m["ticker"] == r) & m["end"].isna()
            if not hit.any():
                raise ValueError(f"调出 {r}({d})时它不在成分里")
            m.loc[hit, "end"] = (_d(d) - timedelta(days=1)).isoformat()
        if a:
            add.append((a, d, None))
    return pd.concat([m, pd.DataFrame(add, columns=["ticker", "start", "end"])], ignore_index=True)


def resolve(ticker: str, start: str) -> str:
    """区间 [start, …) 上的代码 → instrument。先看代码复用规则,再沿改名链走到最新代码。"""
    for t, before, inst in IDENTITY_RULES:
        if t == ticker and start < before:
            return inst
    cur, at = ticker, start
    for _ in range(len(RENAMES) + 1):
        nxt = [(d, new) for old, new, d in RENAMES if old == cur and d >= at]
        if not nxt:
            return cur
        at, cur = min(nxt)
    raise ValueError(f"改名链有环:{ticker}")


def _split_by_rules(m: pd.DataFrame) -> pd.DataFrame:
    """跨越复用日期的区间切成两段(如 FOXA 2004 → 至今切在 2019-03-19)。"""
    rows = []
    for t, s, e in m[["ticker", "start", "end"]].itertuples(index=False):
        cuts = sorted(b for tt, b, _ in IDENTITY_RULES if tt == t and s < b and (e is None or b <= e))
        for b in cuts:
            rows.append((t, s, (_d(b) - timedelta(days=1)).isoformat()))
            s = b
        rows.append((t, s, e))
    return pd.DataFrame(rows, columns=["ticker", "start", "end"])


def build_universe(components: pd.DataFrame, since: str = SINCE) -> pd.DataFrame:
    """→ 列 instrument, member_ticker, start, end(end 含当天,None = 至今)。同一 instrument 首尾相接的区间合并。"""
    m = _split_by_rules(apply_post_fja(member_intervals(components, since)))
    m["instrument"] = [resolve(t, s) for t, s in zip(m["ticker"], m["start"])]
    m = m.sort_values(["instrument", "start"])
    out = []
    for inst, g in m.groupby("instrument", sort=True):
        cur = None
        for t, s, e in g[["ticker", "start", "end"]].itertuples(index=False):
            if cur and cur[3] is not None and _d(s) <= _d(cur[3]) + timedelta(days=1):
                cur[3] = None if e is None else max(cur[3], e)
                if t not in cur[1].split(","):
                    cur[1] += f",{t}"
            elif cur and cur[3] is None:   # 已至今在册,后面的重叠区间并入
                if t not in cur[1].split(","):
                    cur[1] += f",{t}"
            else:
                if cur:
                    out.append(cur)
                cur = [inst, t, s, e]
        out.append(cur)
    u = pd.DataFrame(out, columns=["instrument", "member_ticker", "start", "end"])
    return u[u["end"].isna() | (u["end"] >= since)].reset_index(drop=True)


def ticker_windows(universe: pd.DataFrame) -> dict[str, list[tuple[str, Optional[str]]]]:
    """instrument → [(代码, 该代码作为这家公司代码的最后一天 或 None)]。

    instrument 自己的代码不设上限(yfinance 等按最新代码给全部历史);旧代码只认到改名日前一天,
    之后同名数据多半是别家复用(如 yfinance 的 FB 2025 年起是另一只证券)。
    不用的:"@" 历史公司(数据源按代码给的是现在用这个代码的公司)、按 IDENTITY_RULES 归过来的旧代码
    (如 TT 名下的 IR,现在的 IR 是另一家)。
    """
    out: dict[str, list] = {}
    ruled = {t for t, _, _ in IDENTITY_RULES}
    for inst, tickers in universe.groupby("instrument")["member_ticker"]:
        if "@" in inst:
            out[inst] = [(t, None) for t in DATA_TICKERS.get(inst, [])]
            continue
        names = []
        for ts in tickers:
            names += [t for t in ts.split(",") if t not in names]
        wins = [(inst, None)]
        for t in names:
            if t == inst or t in ruled:
                continue
            outs = [d for old, _, d in RENAMES if old == t]
            last = (_d(max(outs)) - timedelta(days=1)).isoformat() if outs else None
            wins.append((t, last))
        out[inst] = wins
    return out


def rename_successors_outside(universe: pd.DataFrame) -> list[str]:
    """改名后的新代码本身不在成分里的(要单独下载价格)。"""
    members = set()
    for ts in universe["member_ticker"]:
        members.update(ts.split(","))
    return sorted({new for _, new, _ in RENAMES if new not in members})


def members_on(universe: pd.DataFrame, day: str) -> list[str]:
    """某日在标普 500 里的 instrument。"""
    u = universe
    hit = (u["start"] <= day) & (u["end"].isna() | (u["end"] >= day))
    return sorted(u.loc[hit, "instrument"].unique())
