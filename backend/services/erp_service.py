"""D29.9 股权风险溢价(ERP)展示:沪深 300 日度、标普 500 月度,最新值 + 10 年滚动分位 + 估值提示。

只做展示,不进 V5 打分、不做择时(研究结论见 scripts/erp_study.py 和重构清单 D29.9)。
不写库:请求时现算,结果按天存文件缓存 data/cache/erp.json(北京时间日期变了才重算)。
  - 沪深 300:Tushare index_dailybasic 的 PE_TTM(2005 起)、akshare bond_zh_us_rate 的中国 10 年国债
  - 标普 500:Shiller 数据文件 data/external/shiller_ie_data_*.xls(取文件名最新的);盈利往后挪 3 个月算已知。
    这个文件更新慢(目前到 2024-09),结果带数据截止日和"滞后"提示
"""
from __future__ import annotations

import glob
import json
import os
from datetime import datetime
from typing import Optional

import numpy as np
import pandas as pd

import config

CACHE_PATH = os.path.join(config.DATA_DIR, "cache", "erp.json")
SHILLER_GLOB = os.path.join(config.DATA_DIR, "external", "shiller_ie_data_*.xls")
LOW, HIGH = 0.2, 0.8
NOTE = ("研究结论:ERP 不能用来择时(A 股、美股样本外都不如历史均值)。美股 1881–2024 年 ERP 落在 10 年最低 20% 时,"
        "之后一年收益明显偏低(约 5%,其他档 8%–14%),可当作估值偏贵的提示。")


def rolling_pct(s: pd.Series, window: int, min_periods: int) -> pd.Series:
    """截至当期过去 window 期里当期值的分位(只用过去和当期)。"""
    return s.rolling(window, min_periods=min_periods).apply(
        lambda a: (a[:-1] < a[-1]).mean() if len(a) > 1 else np.nan, raw=True)


def load_shiller(path: str, earnings_lag: int = 3) -> pd.DataFrame:
    """Shiller ie_data.xls(Data 页)→ 月度 P、D、E、GS10、全收益指数 tr、ERP(索引月末)。
    时点:E 是截至当月的 12 个月盈利,公布有滞后,往后挪 earnings_lag 个月才算已知;P 是当月日收盘均值。"""
    d = pd.read_excel(path, sheet_name="Data", header=7)
    d = d[pd.to_numeric(d["Date"], errors="coerce").notna()].copy()
    ym = d["Date"].astype(float).map(lambda x: f"{int(x)}-{int(round((x - int(x)) * 100)):02d}")
    d.index = pd.to_datetime(ym) + pd.offsets.MonthEnd(0)
    out = pd.DataFrame({k: pd.to_numeric(d[c], errors="coerce") for k, c in
                        (("P", "P"), ("D", "D"), ("E", "E"), ("gs10", "Rate GS10"))}).dropna(subset=["P"])
    div = out["D"].ffill() / 12
    out["tr"] = (out["P"] + div).div(out["P"].shift(1)).fillna(1).cumprod()
    out["ey"] = out["E"].shift(earnings_lag) / out["P"]
    out["erp"] = out["ey"] - out["gs10"] / 100
    return out


def _label(p: Optional[float]) -> Optional[str]:
    if p is None or p != p:
        return None
    return "偏贵" if p < LOW else ("偏便宜" if p > HIGH else "中性")


def summarize(erp: pd.Series, pct: pd.Series, extra: dict, months_back: int = 120) -> dict:
    """最新值 + 近 months_back 个月的月末序列(画图用)。erp / pct 索引是日期。"""
    e = erp.dropna()
    if e.empty:
        return {"error": "没有数据"}
    last = e.index[-1]
    p = pct.reindex(e.index)
    m = pd.DataFrame({"erp": e, "pct": p}).resample("ME").last().dropna(subset=["erp"])
    m = m[m.index > last - pd.DateOffset(months=months_back)]
    pv = p.iloc[-1]
    return {
        "date": str(last.date()), "erp_pct": round(float(e.iloc[-1]) * 100, 2),
        "pct_10y": None if pv != pv else round(float(pv), 3), "label": _label(pv),
        "mean_10y_pct": round(float(e[e.index > last - pd.DateOffset(years=10)].mean()) * 100, 2),
        **extra,
        "series": [{"date": d.strftime("%Y-%m"), "erp_pct": round(float(r.erp) * 100, 2),
                    "pct_10y": None if r.pct != r.pct else round(float(r.pct), 3)} for d, r in m.iterrows()],
    }


def compute_cn() -> dict:
    import akshare as ak

    from services.tushare_adapter import _pro

    pro = _pro()
    parts = [pro.index_dailybasic(ts_code="000300.SH", start_date=a, end_date=b, fields="trade_date,pe_ttm")
             for a, b in (("20050101", "20141231"), ("20150101", datetime.now().strftime("%Y%m%d")))]
    pe = pd.concat(parts).drop_duplicates("trade_date")
    pe.index = pd.to_datetime(pe.pop("trade_date"))
    pe = pe["pe_ttm"].astype(float).sort_index()
    y = ak.bond_zh_us_rate(start_date="20050101")
    y.index = pd.to_datetime(y["日期"])
    y10 = y["中国国债收益率10年"].astype(float).sort_index().reindex(pe.index).ffill(limit=5) / 100
    ey = 1 / pe.where(pe > 0)
    erp = (ey - y10).dropna()
    pct = rolling_pct(erp, 2440, 750)      # 10 年 ≈ 2440 个交易日,至少 3 年
    last = erp.index[-1]
    return summarize(erp, pct, {"name": "沪深 300", "freq": "日", "pe_ttm": round(float(pe.loc[last]), 2),
                                "earnings_yield_pct": round(float(ey.loc[last]) * 100, 2),
                                "bond_10y_pct": round(float(y10.loc[last]) * 100, 3),
                                "source": "Tushare 指数 PE_TTM、东财 10 年国债(akshare)"})


def compute_us(path: Optional[str] = None) -> dict:
    files = sorted(glob.glob(SHILLER_GLOB))
    path = path or (files[-1] if files else None)
    if not path or not os.path.exists(path):
        return {"error": "没有 Shiller 数据文件(data/external/shiller_ie_data_*.xls)"}
    u = load_shiller(path)
    erp = u["erp"].dropna()
    pct = rolling_pct(erp, 120, 60)
    last = erp.index[-1]
    e_end = u["E"].dropna().index[-1]
    stale_m = (pd.Timestamp.now().to_period("M") - last.to_period("M")).n
    return summarize(erp, pct, {"name": "标普 500", "freq": "月", "pe_ttm": round(float(1 / u.loc[last, "ey"]), 2),
                                "earnings_yield_pct": round(float(u.loc[last, "ey"]) * 100, 2),
                                "bond_10y_pct": round(float(u.loc[last, "gs10"]), 3),
                                "earnings_end": str(e_end.date()), "stale_months": int(stale_m),
                                "source": f"Shiller 数据({os.path.basename(path)});盈利滞后 3 个月计"})


def _today() -> str:
    from zoneinfo import ZoneInfo

    return datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y-%m-%d")


def get_erp(force: bool = False) -> dict:
    today = _today()
    if not force and os.path.exists(CACHE_PATH):
        try:
            with open(CACHE_PATH, encoding="utf-8") as fh:
                hit = json.load(fh)
            if hit.get("cache_date") == today:
                return hit
        except (OSError, ValueError):
            pass
    out: dict = {"cache_date": today, "note": NOTE, "low": LOW, "high": HIGH}
    for k, fn in (("cn", compute_cn), ("us", compute_us)):
        try:
            out[k] = fn()
        except Exception as e:  # noqa: BLE001  一边拉取失败不影响另一边
            out[k] = {"error": f"{type(e).__name__}: {str(e)[:160]}"}
    if not any("error" in (out.get(k) or {}) for k in ("cn",)):
        os.makedirs(os.path.dirname(CACHE_PATH), exist_ok=True)
        tmp = CACHE_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(out, fh, ensure_ascii=False)
        os.replace(tmp, CACHE_PATH)
    return out
