"""按当时能看到的数据重建 V5 的几个维度分(只读,给 D2 / D15 历史检验用,2026-12-09 定)。

线上 V5 的取数大多是"最新一条",只能给今天打分;这里按同一套规则、只用信号日当天及以前的数据重算历史:
  - valuation   估值:daily_basic 的 pe_ttm / pb,行业内分位 × 0.9/0.8/… + 全市场分位(同 valuation_engine),
                周期行业只看 PB,PE、PB 都 ≤ 0 记 0 分
  - technical   技术面:technical_rule_engine.compute_technical_tier,喂信号日及以前最近 120 根前复权 K 线
  - industry    行业景气:板块(申万二级,当前映射)当日等权涨跌在各板块中的分位 → 五档(线上 EPS 修正缺失时的退路),
                与板块 20 日相对"沪深 300 代理"(总市值前 300 只市值加权)的超额 → 五档,两者取平均
  - fundamental 基本面:单季营收 / 净利同比 → 五档,与行业内 ROE 分位五档取中位,再按环比变化 ±1(同 quality_metrics_calc
                + v5_scorer);财报按公告日(report_date)≤ 信号日才算看得到;ROE 按报告期 + 披露期限(年报 120 天、其余 62 天)
  - quality     质量:经营现金流 / 净利、应计比率 → 五档(同 quality_metrics_calc)
资金面(资金流只从 2026-03 起有)、政策 / 新闻 / 情绪(没有历史原始数据)、大盘环境(全市场同分,截面无信息)不重建,只看线上记录。

已知偏差:行业用当前映射(历史换过行业的股票会归错);沪深 300 用市值前 300 代理;财报表 2023 年以前只覆盖约三分之一股票。
"""
from __future__ import annotations

import bisect
from collections import defaultdict
from typing import Iterable, Optional

import numpy as np
import pandas as pd

TIER_DIMS = ("valuation", "technical", "industry", "fundamental", "quality")


def _tier5(pct: pd.Series) -> pd.Series:
    """0–100 分位 → −2..2(≥80 → 2,≥60 → 1,≥40 → 0,≥20 → −1,否则 −2)。"""
    return pd.cut(pct, [-np.inf, 20, 40, 60, 80, np.inf], right=False, labels=[-2, -1, 0, 1, 2]).astype(float)


def _winsor_pct_low_good(x: pd.Series) -> pd.Series:
    """低值好的百分位(0–100),先按 1% / 99% 缩尾。"""
    x = x.dropna()
    if x.empty:
        return x
    lo, hi = x.quantile(0.01), x.quantile(0.99)
    w = x.clip(lo, hi)
    return (1 - (w.rank(method="max") - 1) / max(len(w) - 1, 1)) * 100


# ---------- 估值 ----------

def valuation_day(pe: pd.Series, pb: pd.Series, industry: pd.Series, cycle: pd.Series) -> pd.Series:
    from services.valuation_engine import _industry_blend_weights

    pe_raw, pb_raw = pe, pb
    pe = pe.where(pe > 0).clip(upper=1000.0)
    pb = pb.where(pb > 0)
    mkt_pe, mkt_pb = _winsor_pct_low_good(pe), _winsor_pct_low_good(pb)
    ind = industry.reindex(pe.index).fillna("其他")
    ind_pe = pe.groupby(ind).transform(lambda s: _winsor_pct_low_good(s).reindex(s.index))
    ind_pb = pb.groupby(ind).transform(lambda s: _winsor_pct_low_good(s).reindex(s.index))
    n = pd.concat([pe.notna().groupby(ind).transform("sum"), pb.notna().groupby(ind).transform("sum")], axis=1).max(axis=1)
    w = n.map(lambda k: _industry_blend_weights(int(k))[0])

    def blend(a, b):
        out = a * w + b * (1 - w)
        return out.where(a.notna() & b.notna(), a.fillna(b))

    pe_s, pb_s = blend(ind_pe.reindex(pe.index), mkt_pe.reindex(pe.index)), blend(ind_pb.reindex(pe.index), mkt_pb.reindex(pe.index))
    cyc = cycle.reindex(pe.index).eq(True)
    non_cyc = pd.concat([pe_s, pb_s], axis=1).mean(axis=1)          # 有几个算几个的平均
    comp = non_cyc.where(~cyc, pb_s.fillna(pe_s))
    distressed = (pe_raw.isna() | (pe_raw <= 0)) & (pb_raw.isna() | (pb_raw <= 0))
    comp[distressed.reindex(comp.index).fillna(False)] = 0.0
    return _tier5(comp)


# ---------- 技术面 ----------

def technical_day(ohlcv: dict[str, pd.DataFrame], day: str, bars: int = 120) -> pd.Series:
    """ohlcv: 代码 → 按日期排好的 OHLCV(前复权,index 为 'YYYY-MM-DD')。"""
    from services.technical_rule_engine import compute_technical_tier

    out = {}
    for code, df in ohlcv.items():
        i = df.index.searchsorted(day, side="right")
        if i < 20:
            continue
        w = df.iloc[max(0, i - bars):i]
        if (pd.Timestamp(day) - pd.Timestamp(w.index[-1])).days > 10:
            continue
        try:
            out[code] = float(compute_technical_tier(w)["final_technical_tier"])
        except Exception:
            continue
    return pd.Series(out, dtype=float)


# ---------- 行业景气 ----------

def industry_on(industry, day: str) -> pd.Series:
    """industry 可以是固定的 Series(代码 → 行业),也可以是按日期给 Series 的函数(历史行业)。"""
    return industry(day) if callable(industry) else industry


def industry_panel(close: pd.DataFrame, mv: pd.DataFrame, industry, dates: Iterable[str]) -> pd.DataFrame:
    """→ 日期 × 代码 的行业五档(同一板块同分)。industry 见 industry_on。"""
    ret1 = close.pct_change(fill_method=None)
    ret20 = close / close.shift(20) - 1
    rows = {}
    for d in dates:
        if d not in close.index:
            continue
        ind = industry_on(industry, d).reindex(close.columns).fillna("其他")
        r1, r20 = ret1.loc[d], ret20.loc[d]
        sec1 = r1.groupby(ind).mean()
        sec20 = r20.groupby(ind).mean()
        cnt = r1.notna().groupby(ind).sum()
        sec1, sec20 = sec1[cnt >= 5], sec20[cnt >= 5]
        m = mv.loc[d].reindex(close.columns) if d in mv.index else pd.Series(dtype=float)
        top = m.dropna().nlargest(300).index
        wts = m[top] / m[top].sum() if len(top) else None
        bench20 = float((r20[top] * wts).sum()) if wts is not None and len(top) else float(r20.mean())
        pct1 = sec1.rank(method="max") / len(sec1) * 100 if len(sec1) >= 5 else pd.Series(dtype=float)
        eps_t = _tier5(pct1)
        rs = (sec20 - bench20) * 100
        flow_t = pd.cut(rs, [-np.inf, -5, -2, 2, 5, np.inf], right=False, labels=[-2, -1, 0, 1, 2]).astype(float)
        # 线上:rs ≥ 5 → 2、≥ 2 → 1、≤ −5 → −2、≤ −2 → −1(边界归属差一点不影响)
        sec_t = pd.concat([eps_t, flow_t], axis=1).mean(axis=1).round().clip(-2, 2)
        rows[d] = ind.map(sec_t)
    return pd.DataFrame(rows).T


# ---------- 基本面 / 质量 ----------

_FIN_COLS = "stock_id, report_date, period_end_date, revenue, net_profit, operating_cf, total_assets, accounts_receivable, report_type"


def load_financials(conn) -> dict[int, list[dict]]:
    out: dict[int, list[dict]] = defaultdict(list)
    for r in conn.execute(f"SELECT {_FIN_COLS} FROM financial_reports WHERE period_end_date >= '2012-01-01'"):
        sid, rep, pend = r[0], r[1], r[2]
        vis = rep or (pd.Timestamp(pend) + pd.Timedelta(days=120)).strftime("%Y-%m-%d")
        out[sid].append({"visible": vis, "period_end_date": pend, "revenue": r[3], "net_profit": r[4],
                         "operating_cf": r[5], "total_assets": r[6], "accounts_receivable": r[7], "report_type": r[8]})
    return out


def load_roe(conn) -> dict[int, list[tuple[str, float]]]:
    out: dict[int, list[tuple[str, float]]] = defaultdict(list)
    for sid, pend, roe in conn.execute(
            "SELECT stock_id, calc_date, roe FROM financial_indicators WHERE roe IS NOT NULL AND calc_date >= '2012-01-01'"):
        lag = 120 if str(pend)[5:10] == "12-31" else 62
        out[sid].append(((pd.Timestamp(pend) + pd.Timedelta(days=lag)).strftime("%Y-%m-%d"), float(roe)))
    for v in out.values():
        v.sort()
    return out


def fundamental_quality_day(fin: dict[int, list[dict]], roe: dict[int, list[tuple[str, float]]],
                            code_of: dict[int, str], industry: pd.Series, day: str) -> tuple[pd.Series, pd.Series]:
    from services import quality_metrics_calc as q

    growth_only, qual, delta, roe_now = {}, {}, {}, {}
    for sid, rows in fin.items():
        code = code_of.get(sid)
        if not code:
            continue
        seen = sorted((r for r in rows if r["visible"] <= day), key=lambda r: r["period_end_date"], reverse=True)[:24]
        if not seen or (pd.Timestamp(day) - pd.Timestamp(seen[0]["period_end_date"])).days > 400:
            continue
        series = q._select_quarterly_series(seen)
        g = q._compute_growth_metrics(series, seen)
        if not g.get("latest"):
            continue
        growth_only[code] = q._tier_from_yoy(g["rev_yoy_q"], g["profit_yoy_q"])
        delta[code] = g.get("growth_qoq_delta")
        qrow = q._best_quality_row(series, seen) or g["latest"]
        qual[code] = q._quality_tier(*q._quality_inputs_from_row(qrow))
        rr = roe.get(sid)
        if rr:
            i = bisect.bisect_right([x[0] for x in rr], day)
            if i:
                roe_now[code] = rr[i - 1][1]
    roe_s = pd.Series(roe_now, dtype=float)
    ind = industry.reindex(roe_s.index).fillna("其他")
    roe_pct = roe_s.groupby(ind).rank(method="max", pct=True) * 100
    roe_t = _tier5(roe_pct)
    fund = {}
    for code, gt in growth_only.items():
        rt = roe_t.get(code)
        t = q._median_tier(gt, int(rt)) if rt is not None and rt == rt else gt
        if t is not None and delta.get(code) is not None:
            if delta[code] > 0.5:
                t = min(2, t + 1)
            elif delta[code] < -0.5:
                t = max(-2, t - 1)
        fund[code] = t
    return pd.Series(fund, dtype=float), pd.Series(qual, dtype=float)
