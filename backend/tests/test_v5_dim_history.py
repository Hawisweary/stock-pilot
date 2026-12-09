"""V5 维度历史重建:按当时数据、口径同线上(合成数据)。"""
import numpy as np
import pandas as pd

from services import v5_dim_history as vh


def test_valuation_low_pe_pb_scores_high_and_distressed_zero():
    codes = [f"{600000 + i}" for i in range(50)]
    pe = pd.Series(np.linspace(5, 100, 50), index=codes)
    pb = pd.Series(np.linspace(0.5, 10, 50), index=codes)
    pe.iloc[-1], pb.iloc[-1] = -3.0, -1.0                       # 亏损且净资产为负
    ind = pd.Series("电子", index=codes)
    t = vh.valuation_day(pe, pb, ind, pd.Series(False, index=codes))
    assert t.iloc[0] == 2 and t.iloc[-2] == -2
    assert t.iloc[-1] == -2                                     # 记 0 分 → 最低档


def test_valuation_cycle_industry_uses_pb_only():
    codes = [f"{600000 + i}" for i in range(40)]
    pe = pd.Series(np.linspace(100, 5, 40), index=codes)        # PE 越往后越低
    pb = pd.Series(np.linspace(0.5, 10, 40), index=codes)       # PB 越往后越高
    ind = pd.Series("钢铁", index=codes)
    t = vh.valuation_day(pe, pb, ind, pd.Series(True, index=codes))
    assert t.iloc[0] == 2 and t.iloc[-1] == -2


def test_fundamental_only_sees_reports_announced_by_signal_day():
    rows = []
    for y in (2024, 2025):
        for q, md, rep in (("q1", "03-31", "04-28"), ("h1", "06-30", "08-28"), ("q3", "09-30", "10-28"), ("annual", "12-31", "04-20")):
            ry = y + 1 if q == "annual" else y
            grow = 1.0 if y == 2024 else (1.05 if q != "q3" else 3.0)   # 2025 Q3 暴增
            base = {"q1": 1, "h1": 2, "q3": 3, "annual": 4}[q]
            rows.append({"visible": f"{ry}-{rep}", "period_end_date": f"{y}-{md}", "revenue": 100 * base * grow,
                         "net_profit": 10 * base * grow, "operating_cf": 12 * base * grow, "total_assets": 1000,
                         "accounts_receivable": 10, "report_type": q})
    fin = {1: rows}
    ind = pd.Series({"600000": "电子"})
    before, _ = vh.fundamental_quality_day(fin, {}, {1: "600000"}, ind, "2025-10-27")   # Q3 报告还没出
    after, q = vh.fundamental_quality_day(fin, {}, {1: "600000"}, ind, "2025-10-29")
    assert before["600000"] < after["600000"]
    assert q["600000"] is not None


def test_industry_panel_same_tier_within_sector():
    dates = [d.strftime("%Y-%m-%d") for d in pd.bdate_range("2026-01-01", periods=40)]
    codes = [f"{600000 + i}" for i in range(60)]
    rng = np.random.default_rng(0)
    close = pd.DataFrame(100 * np.exp(np.cumsum(rng.normal(0, 0.01, (40, 60)), axis=0)), index=dates, columns=codes)
    close.iloc[:, :10] *= np.linspace(1, 1.5, 40)[:, None]       # 第一个板块大涨
    mv = pd.DataFrame(1e6, index=dates, columns=codes)
    ind = pd.Series([f"S{i // 10}" for i in range(60)], index=codes)
    p = vh.industry_panel(close, mv, ind, dates[25:])
    d = dates[-1]
    assert p.loc[d, codes[:10]].nunique() == 1 and p.loc[d, codes[0]] == 2


def test_industry_panel_accepts_per_day_mapping():
    dates = [d.strftime("%Y-%m-%d") for d in pd.bdate_range("2026-01-01", periods=30)]
    codes = [f"{600000 + i}" for i in range(30)]
    close = pd.DataFrame(100.0, index=dates, columns=codes)
    close.iloc[:, 0] *= np.linspace(1, 2, 30)                     # 600000 一路涨
    mv = pd.DataFrame(1e6, index=dates, columns=codes)
    early = pd.Series([f"S{i % 6}" for i in range(30)], index=codes)
    late = early.copy(); late["600000"] = "NEW"                   # 后来换了行业
    p = vh.industry_panel(close, mv, lambda d: late if d >= dates[25] else early, dates[21:])
    assert pd.isna(p.loc[dates[-1], "600000"]) or p.loc[dates[-1], "600000"] != p.loc[dates[22], "600000"] \
        or p.loc[dates[-1], codes[6]] != p.loc[dates[22], codes[6]]
