"""美股财报因子(D1 第二批):SEC companyfacts → 某一天当时能看到的财务数 → 日期 × 股票的因子。只读。

不看未来:每个数用第一次公布的值,申报日的**下一个交易日**起才能用;之后的重述不用。
过去 12 个月 = 本年累计 + 上一年全年 − 上一年同期累计;三项都公布了才算,可用日取最晚的那项。
"""
from __future__ import annotations

from typing import Optional

import numpy as np
import pandas as pd

MAX_AGE = 250              # 报告期末距今超过这么多天就不用了(没有按时申报)
SHARE_RANGE = (2e6, 4e10)  # 股数的合理范围:标普 500 里最少的 NVR 约 300 万、最多的英伟达约 250 亿;超出的是申报单位写错(YUM、EIX、CCL 等)或只算 A 类(伯克希尔)
# 字段 → 标签,同一天申报时靠前的优先(不同公司、不同年份用的标签不一样)
FLOWS = {
    "ni": ["NetIncomeLoss", "NetIncomeLossAvailableToCommonStockholdersBasic", "ProfitLoss"],
    "rev": ["RevenueFromContractWithCustomerExcludingAssessedTax", "Revenues", "SalesRevenueNet", "RevenueFromContractWithCustomerIncludingAssessedTax",
            "RevenuesNetOfInterestExpense", "SalesRevenueGoodsNet"],
    "cfo": ["NetCashProvidedByUsedInOperatingActivities", "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations"],
    "capex": ["PaymentsToAcquirePropertyPlantAndEquipment", "PaymentsToAcquireProductiveAssets"],
    "gp": ["GrossProfit"],
    "cogs": ["CostOfRevenue", "CostOfGoodsAndServicesSold", "CostOfGoodsSold"],
}
STOCKS = {"eq": ["StockholdersEquity", "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest"], "assets": ["Assets"]}
FACTORS = {
    "UF01": ("盈利 ÷ 市值", 1), "UF02": ("净资产 ÷ 市值", 1), "UF03": ("营业收入 ÷ 市值", 1), "UF04": ("经营现金流 ÷ 市值", 1),
    "UF05": ("自由现金流 ÷ 市值", 1), "UF06": ("净资产收益率", 1), "UF07": ("毛利 ÷ 总资产", 1), "UF08": ("利润里没收到现金的部分 ÷ 总资产", -1),
    "UF09": ("总资产一年增长", -1), "UF10": ("经营现金流 ÷ 总资产", 1), "UF11": ("盈利一年变化 ÷ 市值", 1), "UF12": ("股本一年增长", -1),
    "UF13": ("营业收入一年增长", 1), "UF14": ("公司规模小", 1), "UF15": ("盈利 ÷ 市值(行业内比)", 1),
}


def _rows(facts: list[dict], tags: list[str], space: str = "us-gaap", unit: str = "USD") -> pd.DataFrame:
    """[(start, end, val, filed)]:同一段期间只留最早公布的那次。facts:现在的主体在前,前身在后。"""
    out = []
    for f in facts:
        g = f.get("facts", {}).get(space, {})
        for p, t in enumerate(tags):
            for x in g.get(t, {}).get("units", {}).get(unit, ()):
                if x.get("form", "").split("/")[0] in ("10-K", "10-Q", "10-KT", "20-F", "40-F", "8-K", "10-12B"):
                    out.append((x.get("start"), x["end"], float(x["val"]), x["filed"], p))
    d = pd.DataFrame(out, columns=["start", "end", "val", "filed", "p"])
    for c in ("start", "end", "filed"):
        d[c] = pd.to_datetime(d[c], errors="coerce")
    d = d[d["filed"] >= d["end"]]
    return d.sort_values(["filed", "p"], kind="stable").drop_duplicates(["start", "end"]).drop(columns="p").reset_index(drop=True)


def ttm(d: pd.DataFrame) -> pd.DataFrame:
    """流量 → 每个报告期末的过去 12 个月。→ [end, val, known]"""
    d = d.dropna(subset=["start"]).copy()
    d["days"] = (d["end"] - d["start"]).dt.days + 1
    year = d[d["days"].between(350, 380)]
    out = [(r.end, r.val, r.filed) for r in year.itertuples()]
    done = set(year["end"])
    part = d[d["days"].between(80, 290) & ~d["end"].isin(done)]
    for e, g in part.groupby("end"):
        c = g.loc[g["days"].idxmax()]                                       # 本年累计(最长的那段)
        fy = year[(year["end"] - (c["start"] - pd.Timedelta(days=1))).abs() <= pd.Timedelta(days=7)]
        prev = d[((d["end"] - (e - pd.Timedelta(days=365))).abs() <= pd.Timedelta(days=10)) & ((d["days"] - c["days"]).abs() <= 10)]
        if len(fy) and len(prev):
            f, q = fy.iloc[0], prev.iloc[0]
            if abs((q["start"] - f["start"]).days) <= 7:                    # 上年同期要从同一个财年起点算
                out.append((e, c["val"] + f["val"] - q["val"], max(c["filed"], f["filed"], q["filed"])))
    return pd.DataFrame(out, columns=["end", "val", "known"]).sort_values(["known", "end"]).drop_duplicates("end").reset_index(drop=True)


def yoy(d: pd.DataFrame) -> pd.DataFrame:
    """每个报告期末 → 一年前同期的值(两期都公布后才可用)。→ [end, val, known]"""
    out = []
    for r in d.itertuples():
        p = d[(d["end"] - (r.end - pd.Timedelta(days=365))).abs() <= pd.Timedelta(days=10)]
        if len(p):
            out.append((r.end, p["val"].iloc[0], max(r.known, p["known"].iloc[0])))
    return pd.DataFrame(out, columns=["end", "val", "known"])


def asof(d: pd.DataFrame, dates: pd.DatetimeIndex, max_age: int = MAX_AGE) -> np.ndarray:
    """每个交易日当时能看到的、报告期最新的那个值;申报日当天不能用。"""
    out = np.full(len(dates), np.nan)
    if d.empty:
        return out
    d = d.sort_values(["known", "end"])
    d = d[d["end"] >= d["end"].cummax()]                                    # 晚到的旧报告期不顶替新的
    i = np.searchsorted(d["known"].to_numpy(), dates.to_numpy(), side="left") - 1    # known < 当天
    ok = i >= 0
    age = (dates.to_numpy()[ok] - d["end"].to_numpy()[i[ok]]).astype("timedelta64[D]").astype(int)
    out[ok] = np.where(age <= max_age, d["val"].to_numpy()[i[ok]], np.nan)
    return out


def share_split(split: pd.Series) -> pd.Series:
    """真的拆 / 合股比例(分拆子公司时数据源记的不整比例不改股数)。"""
    s = split.fillna(1.0)
    near = lambda x: (x - x.round()).abs() < 0.01  # noqa: E731
    return s.where((s > 0) & (near(s) | near(1 / s) | near(s * 2)), 1.0)


def shares(facts: list[dict], split: pd.Series) -> list[pd.DataFrame]:
    """总股本的三个来源,折成"今天的股"口径(乘以之后的拆股比例),按优先级排:
    封面股数(按截止日)、摊薄加权股数、资产负债表上的股数(后两个按申报日:报表会按拆股重述)。"""
    fut = share_split(split)[::-1].cumprod()[::-1]                          # 当天及以后的拆股连乘
    after = lambda t: fut.iloc[k] if (k := fut.index.searchsorted(t, side="right")) < len(fut) else 1.0  # noqa: E731

    def basis(x, base):
        x = x[x["val"].between(*SHARE_RANGE)]
        return pd.DataFrame({"end": x["end"], "val": [v * after(t) for v, t in zip(x["val"], x[base])], "known": x["filed"]}).sort_values(["known", "end"])

    a = basis(_rows(facts, ["EntityCommonStockSharesOutstanding"], "dei", "shares"), "end")
    w = _rows(facts, ["WeightedAverageNumberOfDilutedSharesOutstanding", "WeightedAverageNumberOfSharesOutstandingBasic"], unit="shares")
    w["n"] = (w["end"] - w["start"]).dt.days
    w = basis(w[w["n"].between(80, 380)].sort_values(["end", "n"]).drop_duplicates("end"), "filed")
    c = basis(_rows(facts, ["CommonStockSharesOutstanding"], unit="shares"), "filed")
    if len(a) and len(w):
        # 多类股票的公司,封面可能只有其中一类:和摊薄股数差一倍以上就不用。差几百倍以上是摊薄股数单位写错,封面照用
        m = pd.merge_asof(a.sort_values("end"), w.sort_values("end")[["end", "val"]].rename(columns={"val": "w"}), on="end", direction="nearest",
                          tolerance=pd.Timedelta(days=200))
        q = m["val"] / m["w"]
        a = m[~((q < 0.5) | ((q > 2) & (q < 300)))][["end", "val", "known"]].sort_values(["known", "end"])
        k = (q > 300)
        if k.any():
            w = w.assign(val=np.where(w["val"] < a["val"].median() / 300, np.nan, w["val"])).dropna()
    return [x.reset_index(drop=True) for x in (a, w, c)]


def company(facts: list[dict], split: pd.Series, dates: pd.DatetimeIndex) -> dict[str, np.ndarray]:
    """一家公司:每个交易日当时能看到的财务数。"""
    out = {}
    for k, tags in FLOWS.items():
        t = ttm(_rows(facts, tags))
        out[k] = asof(t, dates)
        if k in ("ni", "rev"):
            out[k + "_1y"] = asof(yoy(t), dates)
    for k, tags in STOCKS.items():
        r = _rows(facts, tags)
        t = pd.DataFrame({"end": r["end"], "val": r["val"], "known": r["filed"]})
        out[k] = asof(t, dates)
        if k == "assets":
            out[k + "_1y"] = asof(yoy(t), dates)
    sh, sh1 = np.full(len(dates), np.nan), np.full(len(dates), np.nan)
    for x in shares(facts, split):                                          # 依次补;一年前的数只和同一来源比
        now = asof(x, dates)
        y1 = asof(x.assign(end=x["end"] + pd.Timedelta(days=365), known=x["known"] + pd.Timedelta(days=365)), dates)
        use = np.isnan(sh) & ~np.isnan(now)
        sh[use], sh1[use] = now[use], y1[use]
    out["sh"], out["sh_1y"] = sh, sh1
    return out


def factors(raw: dict[str, pd.DataFrame], price_today_basis: pd.DataFrame, sic: pd.Series, ok: Optional[pd.DataFrame] = None) -> dict[str, pd.DataFrame]:
    """raw:字段 → 日期 × 股票;price_today_basis:只按真拆股折算的收盘价(和 sh 同口径)。ok:行业内比较的范围。"""
    r, pos = raw, lambda x: x.where(x > 0)  # noqa: E731
    mv = pos(r["sh"] * price_today_basis)
    eq, at, at1 = pos(r["eq"]), pos(r["assets"]), pos(r["assets_1y"])
    fin = [c for c in mv if 6000 <= sic.get(c, 0) < 6500]                    # 银行、券商、保险:毛利、应计、现金流没有可比含义
    nofin = lambda x: x.assign(**{c: np.nan for c in fin})  # noqa: E731
    gp = r["gp"].fillna(r["rev"] - r["cogs"])
    ep = r["ni"] / mv
    x = ep if ok is None else ep.where(ok)
    grp = pd.Series({c: int(sic.get(c, 0)) // 100 for c in ep})
    ind = x.copy() * np.nan
    for _, cs in grp.groupby(grp):
        y = x[cs.index]
        z = y.sub(y.median(axis=1), axis=0)
        z[y.notna().sum(axis=1) < 5] = np.nan                                # 当天同行业不到 5 家,不比
        ind[cs.index] = z
    return {
        "UF01": ep, "UF02": eq / mv, "UF03": pos(r["rev"]) / mv, "UF04": nofin(r["cfo"] / mv),
        "UF05": nofin((r["cfo"] - r["capex"]) / mv), "UF06": r["ni"] / eq, "UF07": nofin(gp / at),
        "UF08": nofin((r["ni"] - r["cfo"]) / at), "UF09": at / at1 - 1, "UF10": nofin(r["cfo"] / at),
        "UF11": (r["ni"] - r["ni_1y"]) / mv, "UF12": r["sh"] / pos(r["sh_1y"]) - 1, "UF13": pos(r["rev"]) / pos(r["rev_1y"]) - 1,
        "UF14": -np.log(mv), "UF15": ind,
    }
