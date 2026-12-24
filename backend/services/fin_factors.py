"""按公告日的财务因子(D12 PIT 财务):任意一天只用当天已经公布的财报。只读。

    from services import fin_factors as ff
    v = ff.load_versions()                         # 三大报表全部版本;开发机没导入就给 staging=下载目录
    e = ff.compute(v)                              # 每次公告后重算一次指标:一行 = 一只股票的一次公告
    p = ff.panels(e, dates, codes)                 # {因子: 日期 × ts_code},日频也行

规则
- 一行版本"最早能被知道的日期"= services/cn_fundamentals 的 known_date;更正、重述从更正公告日起才生效
- 每次公告后看两件事:已公告的最新报告期;往前各期**截至这次公告**的最新版本。同比、过去四个季度都用当时能看到的数
- 晚公告的旧报告期更正会改变同比的基数,但不会把最新报告期往回拨
- 报告期超过 400 天没有更新的作废
- 只用合并报表(report_type 1、4);银行、保险、证券没有毛利率、经营现金流、应计、负债率(口径不可比)
- 单季营收同比优先用 Tushare 财务指标里的 q_sales_yoy:并购重组后,新报告会重述去年的数,而我们存的去年数是旧口径,
  自己除会算出几倍的假增长(约 4%–10% 的公司对不上)。没有这个值才自己算。其他同比没有现成的重述口径,有同样的偏差
- 利润表、现金流量表是年初累计数:单季 = 本期累计 − 上季累计;过去四个季度 = 本期累计 + 上年全年 − 上年同期累计
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

import numpy as np
import pandas as pd

from services import cn_fundamentals as cf

FIELDS = {"income": ["n_income", "n_income_attr_p", "revenue", "oper_cost"], "cashflow": ["n_cashflow_act"],
          "balancesheet": ["total_assets", "total_liab", "total_hldr_eqy_exc_min_int"], "fina_indicator": ["q_sales_yoy"]}
FINANCIAL = ("2", "3", "4")
STALE_DAYS, LAGS = 400, 9
GROWTH = {"rev_g": "单季营收同比", "rev_ttm_g": "近四季营收同比", "np_g": "单季净利同比增加 ÷ 净资产", "np_acc": "净利增速比上一季加快"}
QUALITY = {"roe": "近四季净资产收益率", "roe_chg": "净资产收益率同比变化", "gpa": "毛利 ÷ 总资产", "cfo_a": "经营现金流 ÷ 总资产",
           "accr": "应计(取负)", "lev": "资产负债率(取负)"}
FACTORS = {**GROWTH, **QUALITY}                    # 方向统一成越大越好


QLIB_FIELDS = {f"fin_{k}": (0, 0) for k in FACTORS}   # qlib 里的字段名($fin_roe …);都没有单位,给 expr_check 的 extra_fields 用


def load_versions(lib=None, staging: Optional[str] = None, fields: Optional[dict] = None) -> pd.DataFrame:
    """几张表全部版本,按(股票、报告期、known_date)并成宽表。staging:库里没有财报时读 <staging>/fin/<报表>/*.parquet。"""
    frames, income = [], None
    for stmt, cols in (fields or FIELDS).items():
        ind = stmt == "fina_indicator"                                         # 没有 f_ann_date、报表类型;更正日借用利润表的
        meta = ["end_date", "update_flag"] + ([] if ind else ["report_type", "comp_type"])
        if staging:
            raw = pd.concat([pd.read_parquet(p, columns=["ts_code", "ann_date", *([] if ind else ["f_ann_date"]), *meta, *cols])
                             for p in sorted(Path(staging, "fin", stmt).glob("*.parquet"))])
            d = cf.from_tushare_fin(raw, stmt)[0]
            if stmt == "income":
                income = d
            d = (cf.apply_correction_dates(d, income)[0] if ind else d).reset_index()
        else:
            from services import arctic_store as st

            d = (lib or st.get_library(st.LIB_CN, create=False)).read(cf.symbol_for(stmt), columns=[*meta, *cols]).data.reset_index()
        if not ind:
            d = d[d["report_type"].astype(str).isin(cf.DEFAULT_REPORT_TYPES)]
        d = d.sort_values(["ts_code", "end_date", "known_date", "update_flag", *([] if ind else ["report_type"])], kind="mergesort", na_position="first")
        d = d.drop_duplicates(["ts_code", "end_date", "known_date"], keep="last")
        keep = cols + (["comp_type"] if stmt == "income" else [])
        frames.append(d.set_index(["ts_code", "end_date", "known_date"])[keep])
    v = pd.concat(frames, axis=1).sort_index()
    return v.groupby(level=["ts_code", "end_date"]).ffill().reset_index()      # 三张表公告日不同:后来的表补上,前面的值沿用


def _quarters_back(end: pd.Series, k: int) -> pd.Series:
    return (end.dt.to_period("Q") - k).dt.end_time.dt.normalize()


def compute(v: pd.DataFrame) -> pd.DataFrame:
    """→ 每只股票每次公告后的最新指标:ts_code、known_date、end_date、因子列。"""
    v = v[v["end_date"].dt.is_quarter_end].copy()
    v["known_date"], v["end_date"] = v["known_date"].astype("datetime64[ns]"), v["end_date"].astype("datetime64[ns]")
    e = v.groupby(["ts_code", "known_date"], as_index=False)["end_date"].max()
    e["end_date"] = e.groupby("ts_code")["end_date"].cummax()
    e = e.sort_values("known_date", kind="stable").reset_index(drop=True)
    num = [c for c in v.columns if c not in ("ts_code", "end_date", "known_date", "comp_type")]
    right = v.sort_values("known_date", kind="stable")
    X = {}                                                                     # X[字段][k] = 往前第 k 个季度的报告期,当时能看到的值
    for k in range(LAGS):
        q = pd.DataFrame({"ts_code": e["ts_code"], "known_date": e["known_date"], "end_date": _quarters_back(e["end_date"], k).astype("datetime64[ns]")})
        m = pd.merge_asof(q, right, on="known_date", by=["ts_code", "end_date"], direction="backward")
        for c in num:
            X.setdefault(c, []).append(m[c].to_numpy(float))
        if k == 0:
            fin = m["comp_type"].astype(str).isin(FINANCIAL).to_numpy()
    qn, n = e["end_date"].dt.quarter.to_numpy(), np.arange(len(e))

    def ttm(c: str, back: int = 0) -> np.ndarray:                              # back = 4:上年同期的"过去四个季度"
        a = np.array(X[c])
        year = a[np.minimum(back + qn, LAGS - 1), n]
        return np.where(qn == 4, a[back], a[back] + year - a[back + 4])

    def single(c: str, k: int) -> np.ndarray:
        first = (qn - 1 - k) % 4 == 0                                          # 那一期是一季报:累计就是单季
        return np.where(first, X[c][k], X[c][k] - X[c][k + 1])

    pos = lambda a: np.where(a > 0, a, np.nan)  # noqa: E731
    with np.errstate(all="ignore"):
        eq, ta = np.array(X["total_hldr_eqy_exc_min_int"]), np.array(X["total_assets"])
        avg_eq, avg_ta = pos((eq[0] + eq[4]) / 2), pos((ta[0] + ta[4]) / 2)
        np_ = lambda k: (single("n_income_attr_p", k) - single("n_income_attr_p", k + 4)) / pos(eq[k])  # noqa: E731
        roe = ttm("n_income_attr_p") / avg_eq
        rev_g = single("revenue", 0) / pos(single("revenue", 4)) - 1
        if "q_sales_yoy" in X:
            rev_g = np.where(np.isfinite(X["q_sales_yoy"][0]), X["q_sales_yoy"][0] / 100, rev_g)
        out = {
            "rev_g": rev_g, "rev_ttm_g": ttm("revenue") / pos(ttm("revenue", 4)) - 1,
            "np_g": np_(0), "np_acc": np_(0) - np_(1),
            "roe": roe, "roe_chg": roe - ttm("n_income_attr_p", 4) / pos(eq[4]),
            "gpa": (ttm("revenue") - ttm("oper_cost")) / avg_ta, "cfo_a": ttm("n_cashflow_act") / avg_ta,
            "accr": -(ttm("n_income") - ttm("n_cashflow_act")) / avg_ta, "lev": -np.array(X["total_liab"][0]) / pos(ta[0]),
        }
    for c in ("gpa", "cfo_a", "accr", "lev"):
        out[c] = np.where(fin, np.nan, out[c])
    return e.assign(**{k: np.where(np.isfinite(a), a, np.nan) for k, a in out.items()})


def panels(e: pd.DataFrame, dates: pd.DatetimeIndex, codes, factors=tuple(FACTORS), stale_days: int = STALE_DAYS) -> dict:
    """→ {因子: 日期 × 代码}。公告日当天(收盘后)起可用,到下一次公告为止。"""
    dates, pos = pd.DatetimeIndex(dates), {c: i for i, c in enumerate(codes)}
    d = e[e["ts_code"].isin(pos)].sort_values(["ts_code", "known_date"], kind="stable").reset_index(drop=True)
    at = dates.searchsorted(d["known_date"])
    ok = at < len(dates)
    row = np.full((len(dates), len(pos)), -1, int)
    row[at[ok], d["ts_code"].map(pos).to_numpy(int)[ok]] = np.flatnonzero(ok)     # 同一格后写的是更晚的公告
    row = np.maximum.accumulate(row, axis=0)                                   # d 按股票、日期排,每列里越晚行号越大
    end = d["end_date"].to_numpy()
    live = (row >= 0) & (dates.to_numpy()[:, None] - end[np.maximum(row, 0)] <= np.timedelta64(stale_days, "D"))
    return {f: pd.DataFrame(np.where(live, d[f].to_numpy(float)[np.maximum(row, 0)], np.nan), index=dates, columns=list(codes)) for f in factors}


def composite(z: dict, names, least: int = 2) -> pd.DataFrame:
    """清洗过的几个因子取平均,至少 least 个有值。"""
    n = sum(z[k].notna().astype(int) for k in names)
    return sum(z[k].fillna(0) for k in names) / n.where(n >= least)
