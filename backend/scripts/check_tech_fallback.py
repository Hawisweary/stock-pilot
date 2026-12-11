#!/usr/bin/env python3
"""只读核查:评分历史 comprehensive_scores.technical_score 有多少是从技术分析缓存补的、各来自哪种口径(P16 第 4 条)。

    cd backend && python scripts/check_tech_fallback.py                 # 全部历史
    cd backend && python scripts/check_tech_fallback.py --since 2026-06-01

背景:services/score_history_expand.py 回填评分历史时,当天没有 F003(技术面因子)就取
tech_analysis_cache 里 created_at 早于那天的最近一条 score。缓存里混着两种口径:
- 规则引擎(full_result.engine = technical_rule_v1)
- 早期 LLM 技术分析(没有 engine 字段;5–6 月)
两种分数的口径没对齐过,也没检验过。

还有一处更绕:同一个回填先跑 _forward_fill_score_factors,把 factor_scores.**momentum_score**(动量分)
as-of 写进 F003;F003 又是 factor_factory 从 comprehensive_scores.technical_score 回填的。所以"当天有 F003"
不说明技术分来源独立 —— 可能是动量分冒充技术分,也可能是技术分自己绕了一圈。

本脚本只读,拿每行 technical_score 和几个候选来源逐一比(相等 = 差 < 0.01):
- 当天的技术分析缓存 as-of(created_at 早于评分日零点的最近一条),按来源 规则 / LLM 分
- factor_scores.momentum_score as-of(calc_date ≤ 评分日)
- 都不相等:应是当天正常算出的技术分(规则引擎 / 重算)
另报:当天有没有 F003、补来的缓存比评分日早多少天;F001(综合分)里有多少等于 factor_scores.composite_score
(同一个前填把基本面因子综合写进了 F001)。12/9 起前填不再写 F001 / F003,已写进库的旧值看本脚本结果再定。
据此再决定:去掉缓存补分、去掉 momentum → F003 的前填,还是保持现状。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pandas as pd  # noqa: E402

from db_util import connect_db  # noqa: E402


def analyze(conn, since: str | None = None) -> dict:
    where, args = ("WHERE technical_score IS NOT NULL", [])
    if since:
        where += " AND calc_date >= ?"
        args.append(since)
    cs = pd.read_sql_query(f"SELECT stock_id, calc_date, technical_score FROM comprehensive_scores {where}",
                           conn, params=args)
    if cs.empty:
        return {"rows_with_tech": 0}
    f3 = pd.read_sql_query(
        "SELECT stock_id, date AS calc_date FROM factor_values WHERE factor_id='F003' AND value IS NOT NULL"
        + (" AND date >= ?" if since else ""), conn, params=[since] if since else [])
    f3["has_f003"] = True
    cs = cs.merge(f3.drop_duplicates(), on=["stock_id", "calc_date"], how="left")
    cs["has_f003"] = cs["has_f003"].fillna(False).astype(bool)

    cache = pd.read_sql_query(
        "SELECT stock_id, created_at, score AS cache_score, "
        "COALESCE(json_extract(full_result, '$.engine'), 'llm(无 engine 字段)') AS engine "
        "FROM tech_analysis_cache WHERE score IS NOT NULL", conn)
    cache["ts"] = pd.to_datetime(cache["created_at"], errors="coerce")
    cache = cache.dropna(subset=["ts"]).sort_values("ts")
    cs["ts"] = pd.to_datetime(cs["calc_date"])
    cs = cs.sort_values("ts")
    # 和回填同口径:created_at <= 'YYYY-MM-DD'(字符串比较)= 早于那天零点
    m = pd.merge_asof(cs, cache[["stock_id", "ts", "cache_score", "engine", "created_at"]].rename(columns={"ts": "cts"}),
                      left_on="ts", right_on="cts", by="stock_id", allow_exact_matches=False, direction="backward")

    fs = pd.read_sql_query("SELECT stock_id, calc_date AS fs_date, momentum_score FROM factor_scores "
                           "WHERE momentum_score IS NOT NULL", conn)
    if not fs.empty:
        fs["fts"] = pd.to_datetime(fs["fs_date"])
        m = pd.merge_asof(m.sort_values("ts"), fs.sort_values("fts")[["stock_id", "fts", "momentum_score"]],
                          left_on="ts", right_on="fts", by="stock_id", direction="backward")
    else:
        m["momentum_score"] = float("nan")
    eq_c = (m["technical_score"] - m["cache_score"]).abs() < 0.01
    eq_m = (m["technical_score"] - m["momentum_score"]).abs() < 0.01
    # 动量分(基本面动量)大多是默认值 50.0;技术分恰好也是 50 时相等是巧合,单独列出,不算"动量分冒充技术分"
    tie50 = eq_m & ((m["momentum_score"] - 50).abs() < 0.01)
    m["match"] = "都不相等(当天算出)"
    m.loc[eq_m & ~eq_c & ~tie50, "match"] = "= 动量分(factor_scores)"
    m.loc[eq_m & ~eq_c & tie50, "match"] = "= 动量分但两边都是 50(默认值巧合,不算)"
    m.loc[eq_c & ~eq_m, "match"] = "= 缓存分:" + m["engine"].astype(str)
    m.loc[eq_c & eq_m, "match"] = "= 缓存分且 = 动量分"
    match = {}
    for k, g in m.groupby("match"):
        match[k] = {"rows": int(len(g)), "dates": f"{g['calc_date'].min()}~{g['calc_date'].max()}",
                    "with_f003": int(g["has_f003"].sum())}

    no_f3 = m[~m["has_f003"]]
    filled = no_f3[no_f3["cache_score"].notna()].copy()
    filled["age_days"] = (filled["ts"] - filled["cts"]).dt.days
    filled["same"] = (filled["technical_score"] - filled["cache_score"]).abs() < 1e-6

    def _age(df):
        if df.empty:
            return {}
        q = df["age_days"].quantile([0.5, 0.9, 0.99]).round(0)
        return {"中位": int(q.iloc[0]), "p90": int(q.iloc[1]), "p99": int(q.iloc[2]),
                ">30天": int((df["age_days"] > 30).sum()), ">90天": int((df["age_days"] > 90).sum())}

    by_engine = {}
    for eng, g in filled.groupby("engine"):
        by_engine[eng] = {"rows": int(len(g)), "dates": f"{g['calc_date'].min()}~{g['calc_date'].max()}",
                          "score_equal_cache": int(g["same"].sum()), "cache_age_days": _age(g),
                          "tech_score_mean": round(float(g["technical_score"].mean()), 2)}
    return {
        "rows_with_tech": int(len(m)),
        "with_f003": int(m["has_f003"].sum()),
        "no_f003_cache_available": int(len(filled)),
        "no_f003_no_cache": int(len(no_f3) - len(filled)),
        "fill_by_engine": by_engine,
        "match": match,
        "momentum_is_50": int(((m["momentum_score"] - 50).abs() < 0.01).sum()),
        "f003_tech_score_mean": round(float(m.loc[m["has_f003"], "technical_score"].mean()), 2)
        if m["has_f003"].any() else None,
        "cache_rows_by_engine": cache.groupby("engine").size().astype(int).to_dict(),
    }


def analyze_f001(conn, since: str | None = None) -> dict:
    """F001(综合分)里有多少其实是 factor_scores.composite_score(基本面因子综合,前填写进来的)。"""
    q = "SELECT stock_id, date AS calc_date, value FROM factor_values WHERE factor_id='F001' AND value IS NOT NULL"
    f1 = pd.read_sql_query(q + (" AND date >= ?" if since else ""), conn, params=[since] if since else [])
    if f1.empty:
        return {"rows": 0}
    cs = pd.read_sql_query("SELECT stock_id, calc_date, composite_score, composite_v5 FROM comprehensive_scores", conn)
    fs = pd.read_sql_query("SELECT stock_id, calc_date AS fs_date, composite_score AS fs_comp FROM factor_scores "
                           "WHERE composite_score IS NOT NULL", conn)
    m = f1.merge(cs, on=["stock_id", "calc_date"], how="left")
    m["ts"] = pd.to_datetime(m["calc_date"])
    if not fs.empty:
        fs["fts"] = pd.to_datetime(fs["fs_date"])
        m = pd.merge_asof(m.sort_values("ts"), fs.sort_values("fts")[["stock_id", "fts", "fs_comp"]],
                          left_on="ts", right_on="fts", by="stock_id", direction="backward")
    else:
        m["fs_comp"] = float("nan")

    def eq(col):
        return (m["value"] - m[col]).abs() < 0.01

    fs_only = eq("fs_comp") & ~eq("composite_score") & ~eq("composite_v5")
    return {"rows": int(len(m)), "eq_composite_score": int(eq("composite_score").sum()),
            "eq_composite_v5": int(eq("composite_v5").sum()), "eq_factor_engine_only": int(fs_only.sum()),
            "factor_engine_dates": f"{m.loc[fs_only, 'calc_date'].min()}~{m.loc[fs_only, 'calc_date'].max()}"
            if fs_only.any() else None}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--since", help="只看这天及以后的评分(YYYY-MM-DD)")
    a = ap.parse_args()
    conn = connect_db(ro=True)
    try:
        r = analyze(conn, a.since)
    finally:
        conn.close()
    print("技术面分来源核查(只读)")
    print(f"  有技术分的行:{r.get('rows_with_tech', 0)}")
    if not r.get("rows_with_tech"):
        return
    print(f"  当天有 F003:{r['with_f003']}(F003 行技术分均值 {r['f003_tech_score_mean']})")
    print(f"  没有 F003、缓存能补到:{r['no_f003_cache_available']}")
    print(f"  没有 F003、缓存也没有:{r['no_f003_no_cache']}(这些技术分来自别处,如后来重算)")
    for eng, d in r["fill_by_engine"].items():
        print(f"    来源 {eng}:{d['rows']} 行,{d['dates']},和缓存分相同 {d['score_equal_cache']},"
              f"技术分均值 {d['tech_score_mean']},缓存比评分日早 {d['cache_age_days']}")
    print("  和候选来源逐一比:")
    for k, d in sorted(r["match"].items(), key=lambda kv: -kv[1]["rows"]):
        print(f"    {k}:{d['rows']} 行,{d['dates']}(其中当天有 F003 {d['with_f003']})")
    print(f"  动量分(as-of)正好是 50 的行:{r.get('momentum_is_50', 0)} / {r.get('rows_with_tech', 0)}")
    print(f"  缓存表各来源行数:{r['cache_rows_by_engine']}")
    conn = connect_db(ro=True)
    try:
        f = analyze_f001(conn, a.since)
    finally:
        conn.close()
    print(f"F001(综合分)来源:{f}")


if __name__ == "__main__":
    main()
