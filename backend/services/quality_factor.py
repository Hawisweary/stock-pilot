"""财报质量合成因子 F032(D29.3;Harry 12/24 定进因子库)。研究脚本和每日计算共用这一份公式。

5 个指标(方向统一成越大越好):应计、现金转化、应收异常、存货异常、研发资本化率。
每个指标:统一股票池(research_clean,决策 7)→ 去极值 → 当天 z 分数;5 个取平均,至少 3 个有值。
- 每天只用当天已公布的财报(known_date);报告期超过 400 天没更新的不算;不含银行、保险、证券
- 股票池以外的(ST、上市不满 1 年、成交额最小的 20%)没有值,和检验时一致
- 目前只展示和评估,不进评分、不参与选股

    cd backend && ../venv-quant/bin/python scripts/quality_factor_daily.py --help
"""
from __future__ import annotations

from typing import Optional

import numpy as np
import pandas as pd

FACTOR_ID, NAME = "F032", "quality_composite"
FIELDS = {
    "income": ["n_income", "revenue", "oper_cost", "rd_exp"],
    "cashflow": ["n_cashflow_act"],
    "balancesheet": ["total_assets", "accounts_receiv", "notes_receiv", "inventories", "r_and_d"],
}
METRICS = ("accruals", "cash_conv", "ar_gap", "inv_gap", "rd_cap")
FINANCIAL_COMP = {"2", "3", "4"}
STALE_DAYS = 400


def pit_snapshot(v: pd.DataFrame, day: pd.Timestamp) -> pd.DataFrame:
    """截至 day 已公告:每个 (股票, 报告期) 的最新版本。索引 (ts_code, end_date)。"""
    s = v[v["known_date"] <= day]
    return s.groupby(["ts_code", "end_date"], sort=False).tail(1).set_index(["ts_code", "end_date"])


def _yoy(cur: pd.Series, prev: pd.Series) -> pd.Series:
    return (cur / prev.where(prev > 0) - 1).where(cur.notna())


def metrics_on(snap: pd.DataFrame, day: pd.Timestamp) -> pd.DataFrame:
    """一个时点快照 → 每只股票的 5 个指标(索引 6 位代码)。"""
    if snap.empty:
        return pd.DataFrame(columns=METRICS)
    latest_end = snap.reset_index().groupby("ts_code")["end_date"].max()
    latest_end = latest_end[latest_end >= day - pd.Timedelta(days=STALE_DAYS)]
    ends = pd.DatetimeIndex(latest_end.values)
    idx = pd.MultiIndex.from_arrays([latest_end.index, ends], names=["ts_code", "end_date"])
    cur = snap.reindex(idx)
    prev_idx = pd.MultiIndex.from_arrays([latest_end.index, ends - pd.DateOffset(years=1)], names=idx.names)
    prev = snap.reindex(prev_idx)
    prev.index = idx
    ye_idx = pd.MultiIndex.from_arrays([latest_end.index, pd.to_datetime([f"{d.year - 1}-12-31" for d in ends])],
                                       names=idx.names)
    ye = snap.reindex(ye_idx)
    ye.index = idx

    months = pd.Series(ends.month, index=idx).astype(float)
    ann = 12.0 / months
    avg_ta = pd.concat([cur["total_assets"], ye["total_assets"]], axis=1).mean(axis=1)
    ni, ocf = cur["n_income"], cur["n_cashflow_act"]
    out = pd.DataFrame(index=idx)
    out["accruals"] = -((ni - ocf) / avg_ta.where(avg_ta > 0) * ann)
    out["cash_conv"] = (ocf / ni.where(ni > 0)).clip(-5, 5)
    ar = cur["accounts_receiv"].fillna(0) + cur["notes_receiv"].fillna(0)
    ar_p = prev["accounts_receiv"].fillna(0) + prev["notes_receiv"].fillna(0)
    ar_has = cur["accounts_receiv"].notna() & prev["accounts_receiv"].notna()
    out["ar_gap"] = -(_yoy(ar, ar_p) - _yoy(cur["revenue"], prev["revenue"])).where(ar_has).clip(-5, 5)
    out["inv_gap"] = -(_yoy(cur["inventories"], prev["inventories"]) - _yoy(cur["oper_cost"], prev["oper_cost"])).clip(-5, 5)
    d_dev = cur["r_and_d"].fillna(0) - prev["r_and_d"].fillna(0)
    rd = cur["rd_exp"]
    denom = rd + d_dev.clip(lower=0)
    out["rd_cap"] = -(d_dev.clip(lower=0) / denom.where(denom > 0)).where(rd > 0)
    comp = cur["comp_type"].astype(str)
    out = out[~comp.isin(FINANCIAL_COMP).values]
    out.index = [str(t)[:6] for t in out.index.get_level_values("ts_code")]
    out = out[~out.index.duplicated(keep="last")]   # 同一 6 位代码两个后缀(如迁板)只留一个
    return out.replace([np.inf, -np.inf], np.nan)


def combine(z: list[pd.DataFrame]) -> pd.DataFrame:
    """清洗过的 5 个指标取平均,至少 3 个有值。"""
    cnt = sum(x.notna().astype(int) for x in z)
    return sum(x.fillna(0) for x in z) / cnt.where(cnt >= 3)


def for_days(days: list, lib=None, staging: Optional[str] = None, versions: Optional[pd.DataFrame] = None) -> pd.DataFrame:
    """→ 交易日 × 6 位代码。只读 ArcticDB(staging:开发机库里没有财报 / 历史名称时用下载目录)。"""
    from services import fin_factors as ff
    from services import research_clean as rc
    from services.study_inputs import relabel

    days = sorted(pd.Timestamp(d) for d in days)
    ctx = rc.load_context(days[0].strftime("%Y-%m-%d"), days[-1].strftime("%Y-%m-%d"), lib=lib, staging=staging)
    mask = relabel(ctx.pool.mask)
    have = [d for d in days if d.strftime("%Y-%m-%d") in mask.index]
    if not have:
        return pd.DataFrame()
    v = versions if versions is not None else ff.load_versions(lib, staging, FIELDS)
    rows: dict = {m: {} for m in METRICS}
    for d in have:
        m = metrics_on(pit_snapshot(v, d), d)
        for k in METRICS:
            rows[k][d.strftime("%Y-%m-%d")] = m[k]
    pool = rc.Pool(mask, ctx.pool.dropped, ctx.pool.rules)
    return combine([rc.clean(pd.DataFrame(rows[k]).T.reindex(columns=mask.columns), pool).values for k in METRICS])


def write(conn, panel: pd.DataFrame, min_rows: int = 1000) -> dict:
    """写 factor_values(值留 4 位小数,带当天排名),一天一个事务。某天不到 min_rows 只有值就不写,算没做成。"""
    row = conn.execute("SELECT name FROM factor_registry WHERE factor_id=?", (FACTOR_ID,)).fetchone()
    if row and row[0] != NAME:
        raise RuntimeError(f"{FACTOR_ID} 已被「{row[0]}」占用,不写")
    ids = {str(c): int(i) for i, c in conn.execute("SELECT id, code FROM stocks WHERE is_active=1") if c}
    out, thin = {}, []
    for d, x in panel.iterrows():
        x = x.dropna()
        x = x[x.index.isin(ids)]
        if len(x) < min_rows:
            thin.append(d)
            continue
        rank = x.rank(ascending=False, method="first").astype(int)
        conn.execute("DELETE FROM factor_values WHERE factor_id=? AND date=?", (FACTOR_ID, d))      # 重算那天:退出股票池的不留旧值
        conn.executemany("INSERT INTO factor_values (stock_id, date, factor_id, value, rank) VALUES (?,?,?,?,?)",
                         [(ids[c], d, FACTOR_ID, round(float(val), 4), int(rank[c])) for c, val in x.items()])
        conn.commit()
        out[d] = len(x)
    return {"days": len(out), "rows": sum(out.values()), "thin": thin, "per_day": out}
