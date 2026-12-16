"""统一选股 — 回测与模拟盘共用 Top N 逻辑。"""
from __future__ import annotations

import math
import os
import sqlite3
from typing import List, Optional

import config
from config import DB_PATH
from services.strategy_registry import (
    effective_v5_strategy,
    get_meta,
    is_factor_id,
    normalize_strategy_id,
)
from services.strategies.sector_rotation_select import (
    sector_rotation_day_scores,
    select_sector_rotation,
)
from services.strategies.turtle import turtle_score
from services.score_sql import per_stock_latest_quality_join
from services.strategy_types import SelectedStock
from services.v5_score_query import fetch_latest_top_n, resolve_score_spec


def _current_regime(conn: sqlite3.Connection) -> str:
    try:
        row = conn.execute(
            """SELECT regime FROM market_regime_daily
               ORDER BY trade_date DESC LIMIT 1"""
        ).fetchone()
        return str(row[0]) if row else "oscillation"
    except sqlite3.OperationalError:
        return "oscillation"


def _row_to_selected(r: sqlite3.Row | dict) -> SelectedStock:
    d = dict(r)
    return SelectedStock(
        stock_id=int(d["stock_id"]),
        code=str(d["code"]),
        name=str(d.get("name") or ""),
        score=float(d["score"]),
    )


V5_EXCLUDE_FRAC = 0.2  # 排除条件:截面最差 20%(研究口径同 scripts/v5_variants_study.py)


def v5_exclude_kinds() -> set[str]:
    """AFR_V5_EXCLUDE = vol(高波动)、vstab(量能乱),逗号分隔;默认空 = 不排除(2026-12-09 研究,只装不开)。
    只作用于按 V5 综合分选股的策略(composite / index_enhance)。"""
    raw = os.getenv("AFR_V5_EXCLUDE", "")
    return {k for k in (x.strip().lower() for x in raw.split(",")) if k in ("vol", "vstab")}


def v5_excluded_ids(conn: sqlite3.Connection, kinds: set[str], *, lookback: int = 20) -> set[int]:
    """活跃股里低波动分 / 量能平稳分各自最差 V5_EXCLUDE_FRAC 的股票 id(行情读法同 _select_by_quotes)。"""
    if not kinds:
        return set()
    from services.live_quotes import rows as _live_rows, use_live_arctic

    live = use_live_arctic()
    need = lookback + 5
    vol: dict[int, float] = {}
    vstab: dict[int, float] = {}
    for (sid,) in conn.execute("SELECT id FROM stocks WHERE is_active=1").fetchall():
        if live:
            qrows = _live_rows(sid, need, ("trade_date", "close", "volume"))
        else:
            qrows = conn.execute(
                """SELECT trade_date, close, volume FROM stock_daily_quotes
                   WHERE stock_id=? AND close IS NOT NULL ORDER BY trade_date DESC LIMIT ?""",
                (sid, need),
            ).fetchall()
        if "vol" in kinds:
            v = _low_volatility_score_from_quotes(qrows)
            if v is not None:
                vol[int(sid)] = v
        if "vstab" in kinds:
            v = _volume_stability_score_from_quotes(qrows)
            if v is not None:
                vstab[int(sid)] = v
    return _worst_frac(vol, vstab)


def _worst_frac(*score_maps: dict) -> set:
    """每个分数表各取最差 V5_EXCLUDE_FRAC,合并。"""
    out: set = set()
    for scores in score_maps:
        if scores:
            cut = sorted(scores.values())[int(len(scores) * V5_EXCLUDE_FRAC)]
            out |= {k for k, v in scores.items() if v < cut}
    return out


def backtest_excluded_codes(
    quotes: dict, dates: list, di: int, codes, kinds: set[str], *, lookback: int = 20
) -> set[str]:
    """回测版 v5_excluded_ids:用回测内存行情,截至 dates[di](含)往前 lookback+5 根,口径同线上。"""
    if not kinds:
        return set()
    window = dates[max(0, di - lookback - 4): di + 1][::-1]  # DESC
    vol: dict[str, float] = {}
    vstab: dict[str, float] = {}
    for code in codes:
        q = quotes.get(code) or {}
        rows = [(d, q[d].get("close"), q[d].get("volume")) for d in window if d in q and q[d].get("close")]
        if "vol" in kinds:
            v = _low_volatility_score_from_quotes(rows)
            if v is not None:
                vol[code] = v
        if "vstab" in kinds:
            v = _volume_stability_score_from_quotes(rows)
            if v is not None:
                vstab[code] = v
    return _worst_frac(vol, vstab)


def _select_v5(
    conn: sqlite3.Connection,
    strategy: str,
    min_score: float,
    top_n: int,
) -> List[SelectedStock]:
    key = effective_v5_strategy(strategy)
    spec = resolve_score_spec(key)
    if not spec:
        return []
    kinds = v5_exclude_kinds() if key == "composite" else set()
    if not kinds:
        rows = fetch_latest_top_n(conn, spec, min_score, top_n)
        return [_row_to_selected(r) for r in rows]
    bad = v5_excluded_ids(conn, kinds)
    rows = fetch_latest_top_n(conn, spec, min_score, top_n + len(bad) + 50)
    out = [_row_to_selected(r) for r in rows if int(r["stock_id"]) not in bad]
    return out[:top_n]


MOMENTUM_SCORE_K = 10.0  # 10 日累计涨幅 → 0–100 分的 logistic 斜率:0%→50,+6%≈65,+10%≈73,+20%≈88


def momentum_score_from_closes(closes: list) -> Optional[float]:
    """纯动量分(只看价格趋势):10 日累计收益映射到 0–100;20 日动量为负且近 10 日还在加速下行 → None(崩溃过滤)。

    2026-12-07 起拆分:原公式里的量能平稳项挪到独立的「量能平稳」策略(volume_stability_score_from_volumes),
    低波动项系数只有 0.0035、对总分几乎没影响,一并去掉。
    """
    if len(closes) < 12:
        return None
    rets = [(closes[i] / closes[i - 1]) - 1 for i in range(1, len(closes)) if closes[i - 1] > 0]
    if len(rets) < 10:
        return None
    mom10 = sum(rets[-10:])
    mom20 = sum(rets[-20:]) if len(rets) >= 20 else mom10
    if mom20 < 0 and mom10 < mom20:
        return None
    return round(100 / (1 + math.exp(-MOMENTUM_SCORE_K * mom10)), 2)


def volume_stability_score_from_volumes(volumes: list) -> Optional[float]:
    """量能平稳分:当天成交量越接近窗口均量越高,10 / (|当天量/均量 − 1| + 0.1),范围 (0, 100]。

    偏离 0%→100,10%→50,40%→20。当天无成交(停牌)→ None。成交量单位须一致(SQLite 手/股混用时偏离会失真,
    AFR_LIVE_ENGINE=arctic 读按股成交量没有这个问题)。
    """
    vols = [float(v or 0) for v in volumes]
    if len(vols) <= 5 or vols[-1] <= 0:
        return None
    avg = sum(vols) / len(vols)
    if avg <= 0:
        return None
    return round(10 / (abs(vols[-1] / avg - 1) + 0.1), 2)


LOW_VOL_SCORE_K = 50.0  # 日收益标准差 → 0–100:1%→66.7,2%→50,3%→40


def low_volatility_score_from_closes(closes: list) -> Optional[float]:
    """低波动分(候选策略,2026-12-08):日收益标准差越小分越高,100 / (1 + 50·sd)。

    研究脚本里「只看低波动」前 10 只年化 +9.9%、夏普 0.79,对未来 20 日收益 Rank IC +0.099。
    价格一点不动(sd=0,多半是停牌)→ None。
    """
    rets = [(closes[i] / closes[i - 1]) - 1 for i in range(1, len(closes)) if closes[i - 1] > 0]
    if len(rets) < 10:
        return None
    m = sum(rets) / len(rets)
    sd = math.sqrt(sum((x - m) ** 2 for x in rets) / len(rets))
    if sd <= 0:
        return None
    return round(100 / (1 + LOW_VOL_SCORE_K * sd), 2)


def _low_volatility_score_from_quotes(rows: list) -> Optional[float]:
    """rows: DESC 序 (trade_date, close, volume)。当天无成交(停牌)→ None。"""
    if len(rows) < 12 or not float(rows[0][2] or 0) > 0:
        return None
    return low_volatility_score_from_closes([float(r[1]) for r in reversed(rows) if r[1]])


def _momentum_score_from_quotes(rows: list) -> Optional[float]:
    """rows: DESC 序 (trade_date, close, volume)。纯动量分。"""
    if len(rows) < 12:
        return None
    closes = [float(r[1]) for r in reversed(rows) if r[1]]
    return momentum_score_from_closes(closes)


def _volume_stability_score_from_quotes(rows: list) -> Optional[float]:
    """rows: DESC 序 (trade_date, close, volume)。量能平稳分。"""
    if len(rows) < 12:
        return None
    return volume_stability_score_from_volumes([r[2] for r in reversed(rows) if r[1]])


def momentum_crash_reason(rows: list) -> str | None:
    """检测单票动量崩溃：5日跌幅超阈值且10日动量转负。"""
    if len(rows) < 12:
        return None
    rows = list(reversed(rows))
    closes = [float(r[1]) for r in rows if r[1]]
    if len(closes) < 6:
        return None
    rets = [(closes[i] / closes[i - 1]) - 1 for i in range(1, len(closes))]
    ret5 = (closes[-1] / closes[-6] - 1) * 100 if len(closes) >= 6 else 0
    mom10 = sum(rets[-10:]) if len(rets) >= 10 else sum(rets)
    if ret5 <= config.MOMENTUM_CRASH_5D_PCT and mom10 < 0:
        return "momentum_crash"
    return None


def _select_by_quotes(
    conn: sqlite3.Connection,
    min_score: float,
    top_n: int,
    lookback: int,
    scorer,
    *,
    bear_bonus: bool,
) -> List[SelectedStock]:
    """逐股取最近 lookback+5 天 (trade_date, close, volume) 打分,取 top_n。动量 / 量能平稳共用。"""
    eff_min = min_score
    if bear_bonus and _current_regime(conn) in config.MOMENTUM_BEAR_REGIMES:
        eff_min = min_score + config.MOMENTUM_BEAR_MIN_SCORE_BONUS
    stocks = conn.execute(
        "SELECT id, code, name FROM stocks WHERE is_active=1"
    ).fetchall()
    scored: list[SelectedStock] = []
    need = lookback + 5
    from services.live_quotes import rows as _live_rows, use_live_arctic

    live = use_live_arctic()  # D7 第 3 批 ③:ArcticDB 前复权 + 按股成交量
    for sid, code, name in stocks:
        if live:
            qrows = _live_rows(sid, need, ("trade_date", "close", "volume"))
        else:
            qrows = conn.execute(
                """SELECT trade_date, close, volume FROM stock_daily_quotes
                   WHERE stock_id=? AND close IS NOT NULL
                   ORDER BY trade_date DESC LIMIT ?""",
                (sid, need),
            ).fetchall()
        sc = scorer(qrows)
        if sc is not None and sc >= eff_min:
            scored.append(SelectedStock(int(sid), code, name or "", sc))
    scored.sort(key=lambda x: -x.score)
    return scored[:top_n]


def _select_momentum(
    conn: sqlite3.Connection,
    min_score: float,
    top_n: int,
    lookback: int = 20,
) -> List[SelectedStock]:
    """纯动量;熊市状态门槛 +MOMENTUM_BEAR_MIN_SCORE_BONUS。"""
    return _select_by_quotes(
        conn, min_score, top_n, lookback, _momentum_score_from_quotes, bear_bonus=True,
    )


def _select_volume_stability(
    conn: sqlite3.Connection,
    min_score: float,
    top_n: int,
    lookback: int = 20,
) -> List[SelectedStock]:
    """量能平稳(从原动量公式拆出来的量能项)。"""
    return _select_by_quotes(
        conn, min_score, top_n, lookback, _volume_stability_score_from_quotes, bear_bonus=False,
    )


def _select_low_volatility(
    conn: sqlite3.Connection,
    min_score: float,
    top_n: int,
    lookback: int = 20,
) -> List[SelectedStock]:
    """低波动(候选,只开放回测)。"""
    return _select_by_quotes(
        conn, min_score, top_n, lookback, _low_volatility_score_from_quotes, bear_bonus=False,
    )


def _select_reversal(
    conn: sqlite3.Connection,
    min_score: float,
    top_n: int,
) -> List[SelectedStock]:
    latest = conn.execute(
        "SELECT MAX(date) FROM factor_values WHERE factor_id='F020'",
    ).fetchone()
    if not latest or not latest[0]:
        return []
    dt = latest[0]
    # 跳过 quality_score 为空的"半行"(评分历史补的空缺日、或当天 V5 没跑完),否则全部按质量 0 筛掉
    join_cs = per_stock_latest_quality_join("cs")
    rows = conn.execute(
        f"""
        SELECT DISTINCT s.id AS stock_id, s.code, s.name, fv.value AS score
        FROM factor_values fv
        JOIN stocks s ON fv.stock_id = s.id
        {join_cs}
        WHERE fv.factor_id='F020' AND fv.date=? AND s.is_active=1
          AND fv.value IS NOT NULL AND fv.value >= ?
          AND COALESCE(cs.quality_score, 0) >= 40
          AND COALESCE(cs.veto_status, '') != 'exclude'
        ORDER BY fv.value DESC LIMIT ?
        """,
        (dt, min_score, top_n),
    ).fetchall()
    return [_row_to_selected(r) for r in rows]


def _select_dividend_defensive(
    conn: sqlite3.Connection,
    min_score: float,
    top_n: int,
) -> List[SelectedStock]:
    join_cs = per_stock_latest_quality_join("cs")
    rows = conn.execute(
        f"""
        SELECT s.id AS stock_id, s.code, s.name,
               cs.quality_score, cs.val_score, vs.dividend_yield
        FROM stocks s
        {join_cs}
        LEFT JOIN (
            SELECT stock_id,
                   COALESCE(dividend_yield, dividend_yield_ttm) AS dividend_yield
            FROM valuation_snapshots v1
            WHERE COALESCE(v1.dividend_yield, v1.dividend_yield_ttm) IS NOT NULL
              AND v1.as_of_date = (
                SELECT MAX(v2.as_of_date) FROM valuation_snapshots v2
                WHERE v2.stock_id = v1.stock_id
                  AND COALESCE(v2.dividend_yield, v2.dividend_yield_ttm) IS NOT NULL
              )
        ) vs ON vs.stock_id = s.id
        WHERE s.is_active=1
          AND COALESCE(cs.quality_score, 0) >= 50
          AND COALESCE(vs.dividend_yield, 0) >= 2.0
          AND COALESCE(cs.veto_status, '') != 'exclude'
        """,
    ).fetchall()
    scored: list[SelectedStock] = []
    for r in rows:
        q = float(r["quality_score"] or 0)
        v = float(r["val_score"] or 0)
        dy = float(r["dividend_yield"] or 0)
        score = round(0.4 * q + 0.3 * v + 0.3 * min(dy * 10, 100), 2)
        if score >= min_score:
            scored.append(
                SelectedStock(int(r["stock_id"]), str(r["code"]), str(r["name"] or ""), score)
            )
    scored.sort(key=lambda x: -x.score)
    return scored[:top_n]


def _resolve_factor_id(strategy: str, combination_id: int | None) -> Optional[str]:
    key = normalize_strategy_id(strategy)
    meta = get_meta(key)
    if meta and meta.factor_id:
        return meta.factor_id
    if is_factor_id(key):
        return key.upper()
    if key == "factor_combination" or combination_id:
        if not combination_id:
            return None
        from services.factor_combinations import get_combination

        combo = get_combination(combination_id)
        if not combo:
            return None
        return combo.get("output_factor_id")
    return None


def _select_factor(
    conn: sqlite3.Connection,
    factor_id: str,
    min_score: float,
    top_n: int,
) -> List[SelectedStock]:
    latest = conn.execute(
        "SELECT MAX(date) FROM factor_values WHERE factor_id=?",
        (factor_id,),
    ).fetchone()
    if not latest or not latest[0]:
        return []
    dt = latest[0]
    rows = conn.execute(
        """SELECT s.id AS stock_id, s.code, s.name, fv.value AS score
           FROM factor_values fv
           JOIN stocks s ON fv.stock_id = s.id
           WHERE fv.factor_id=? AND fv.date=? AND s.is_active=1
             AND fv.value IS NOT NULL AND fv.value >= ?
           ORDER BY fv.value DESC LIMIT ?""",
        (factor_id, dt, min_score, top_n),
    ).fetchall()
    return [_row_to_selected(r) for r in rows]


def _select_dual_ma(
    conn: sqlite3.Connection,
    min_score: float,
    top_n: int,
) -> List[SelectedStock]:
    """双均线:F031 是 [-1,1] 金叉信号因子,不能套 0-100 的 min_score(否则恒空)。
    改为「金叉股(F031>=0.5)∩ 按 V5 综合分排序」取 top_n —— 技术金叉 + 基本面好。
    """
    latest = conn.execute("SELECT MAX(date) FROM factor_values WHERE factor_id='F031'").fetchone()
    if not latest or not latest[0]:
        return []
    dt = latest[0]
    golden = {
        r[0] for r in conn.execute(
            "SELECT stock_id FROM factor_values WHERE factor_id='F031' AND date=? AND value>=0.5",
            (dt,),
        )
    }
    if not golden:
        return []
    spec = resolve_score_spec("composite")
    if spec:  # 金叉股里按 V5 综合分排序
        ranked = fetch_latest_top_n(conn, spec, 0.0, 100000)
        out: list[SelectedStock] = []
        for r in ranked:
            sid = r["stock_id"] if hasattr(r, "keys") else r[0]
            if sid in golden:
                out.append(_row_to_selected(r))
                if len(out) >= top_n:
                    break
        if out:
            return out
    # 回退:无 V5 分时,直接取金叉股(按代码稳定序)
    rows = conn.execute(
        """SELECT s.id AS stock_id, s.code, s.name, fv.value AS score
           FROM factor_values fv JOIN stocks s ON fv.stock_id=s.id
           WHERE fv.factor_id='F031' AND fv.date=? AND fv.value>=0.5 AND s.is_active=1
           ORDER BY s.code LIMIT ?""",
        (dt, top_n),
    ).fetchall()
    return [_row_to_selected(r) for r in rows]


def _turtle_live_score(
    conn: sqlite3.Connection,
    stock_id: int,
    entry: int = 20,
) -> Optional[float]:
    from services.live_quotes import rows as _live_rows, use_live_arctic

    if use_live_arctic():  # D7 第 3 批 ③
        rows = _live_rows(stock_id, entry + 2, ("trade_date", "close", "high", "low"))
    else:
        rows = conn.execute(
            """SELECT trade_date, close, high, low FROM stock_daily_quotes
               WHERE stock_id=? AND close IS NOT NULL
               ORDER BY trade_date DESC LIMIT ?""",
            (stock_id, entry + 2),
        ).fetchall()
    if len(rows) < entry + 1:
        return None
    rows = list(reversed(rows))
    dates = [str(r[0]) for r in rows]
    series = {
        str(r[0]): {
            "close": float(r[1]),
            "high": float(r[2] or r[1]),
            "low": float(r[3] or r[1]),
        }
        for r in rows
    }
    return turtle_score(series, dates, len(dates) - 1, entry=entry)


def _select_turtle(
    conn: sqlite3.Connection,
    min_score: float,
    top_n: int,
    lookback: int = 20,
) -> List[SelectedStock]:
    entry = max(10, lookback)
    stocks = conn.execute(
        "SELECT id, code, name FROM stocks WHERE is_active=1"
    ).fetchall()
    scored: list[SelectedStock] = []
    for sid, code, name in stocks:
        sc = _turtle_live_score(conn, int(sid), entry=entry)
        if sc is not None and sc >= min_score:
            scored.append(SelectedStock(int(sid), code, name or "", sc))
    scored.sort(key=lambda x: -x.score)
    return scored[:top_n]


def select_top_n(
    conn: sqlite3.Connection | None = None,
    *,
    strategy: str = "composite",
    top_n: int = 5,
    min_score: float = 50.0,
    combination_id: int | None = None,
    lookback: int = 20,
    sector_window: int = 5,
    per_sector: int = 2,
) -> tuple[List[SelectedStock], str | None]:
    """
    返回 (选股列表, error)。
    error 非空时列表为空。
    """
    external = conn is not None
    if conn is None:
        conn = sqlite3.connect(DB_PATH)
        conn.row_factory = sqlite3.Row

    key = normalize_strategy_id(strategy)
    meta = get_meta(key)
    if not meta:
        if not external:
            conn.close()
        return [], f"未知策略: {strategy}"

    if meta.requires_combination_id and not combination_id:
        if not external:
            conn.close()
        return [], "factor_combination 需 combination_id"

    try:
        if meta.kind == "v5":
            rows = _select_v5(conn, key, min_score, top_n)
        elif meta.kind == "momentum":
            rows = _select_momentum(conn, min_score, top_n, lookback=lookback)
        elif meta.kind == "volume":
            rows = _select_volume_stability(conn, min_score, top_n, lookback=lookback)
        elif meta.kind == "lowvol":
            rows = _select_low_volatility(conn, min_score, top_n, lookback=lookback)
        elif meta.kind == "defensive":
            rows = _select_dividend_defensive(conn, min_score, top_n)
        elif meta.id == "reversal":
            rows = _select_reversal(conn, min_score, top_n)
        elif meta.id == "dual_ma":
            rows = _select_dual_ma(conn, min_score, top_n)
        elif meta.kind in ("factor", "combo"):
            fid = _resolve_factor_id(key, combination_id)
            if not fid:
                if not external:
                    conn.close()
                return [], "合成方案不存在或未 materialize"
            rows = _select_factor(conn, fid, min_score, top_n)
        elif meta.kind == "turtle":
            rows = _select_turtle(conn, min_score, top_n, lookback=lookback)
        elif meta.kind == "sector":
            rows, _, _, err = select_sector_rotation(
                conn,
                top_n=top_n,
                window_days=sector_window,
                per_sector=per_sector,
                min_score=min_score,
            )
            if err and not rows:
                if not external:
                    conn.close()
                return [], err
        else:
            rows = []
    finally:
        if not external:
            conn.close()

    strategy_key = meta.id
    if meta.kind == "combo" and combination_id:
        strategy_key = f"combo#{combination_id}"

    if not rows:
        return [], f"策略 {strategy_key} 无符合条件的股票"

    return rows, None


DIVIDEND_DEFENSIVE_DY_POOL = 10
DIVIDEND_DEFENSIVE_VOL_WINDOW = 60


def nearest_score_snap(score_snap: dict, code: str, dt: str) -> Optional[float]:
    """回测：取不晚于 dt 的最近因子/V5 分;没有则 None。"""
    if code not in score_snap:
        return None
    best = None
    for sd in sorted(score_snap[code].keys()):
        if sd <= dt:
            best = sd
    # 没有不晚于 dt 的分数 = 当时还没有评分,不能用之后的分数补(原先回退到最早一条,是前视)
    return score_snap[code].get(best) if best else None


def nearest_dividend_yield(dividend_snap: dict[str, dict[str, float]], code: str, dt: str) -> Optional[float]:
    """回测：取不晚于 dt 的最近股息率快照。"""
    if code not in dividend_snap:
        return None
    best = None
    for sd in sorted(dividend_snap[code].keys()):
        if sd <= dt:
            best = sd
    # 同上:当时还没有股息率快照就不算,不用之后的快照补
    dy = dividend_snap[code].get(best) if best else None
    return float(dy) if dy is not None and dy > 0 else None


def load_dividend_yield_snap(
    conn: sqlite3.Connection,
    start_str: str,
    end_str: str,
) -> dict[str, dict[str, float]]:
    """code -> as_of_date -> dividend_yield（用于红利防御回测）。"""
    snap: dict[str, dict[str, float]] = {}
    rows = conn.execute(
        """SELECT s.code, vs.as_of_date,
                  COALESCE(vs.dividend_yield, vs.dividend_yield_ttm) AS dy
           FROM valuation_snapshots vs
           JOIN stocks s ON s.id = vs.stock_id AND s.is_active = 1
           WHERE vs.as_of_date BETWEEN ? AND ?
             AND COALESCE(vs.dividend_yield, vs.dividend_yield_ttm) IS NOT NULL
             AND COALESCE(vs.dividend_yield, vs.dividend_yield_ttm) > 0""",
        (start_str, end_str),
    ).fetchall()
    for code, as_of, dy in rows:
        if not code or dy is None:
            continue
        snap.setdefault(str(code), {})[str(as_of)] = float(dy)
    return snap


def realized_volatility(
    quotes: dict,
    dates: list[str],
    di: int,
    code: str,
    window: int = DIVIDEND_DEFENSIVE_VOL_WINDOW,
) -> Optional[float]:
    """年化已实现波动率（仅用到 di 及之前数据）。"""
    series = quotes.get(code) or {}
    window_dates = dates[max(0, di - window + 1) : di + 1]
    closes = [float(series[d]["close"]) for d in window_dates if d in series and series[d].get("close")]
    if len(closes) < max(20, window // 2):
        return None
    rets = [(closes[i] / closes[i - 1]) - 1 for i in range(1, len(closes)) if closes[i - 1] > 0]
    if len(rets) < 10:
        return None
    mean = sum(rets) / len(rets)
    var = sum((r - mean) ** 2 for r in rets) / len(rets)
    return math.sqrt(var) * math.sqrt(252)


def dividend_defensive_day_scores(
    *,
    available: dict[str, float],
    quotes: dict,
    dates: list[str],
    di: int,
    dt: str,
    dividend_snap: dict[str, dict[str, float]],
    top_n: int = 5,
    dy_pool: int = DIVIDEND_DEFENSIVE_DY_POOL,
    vol_window: int = DIVIDEND_DEFENSIVE_VOL_WINDOW,
    min_score: float = 50.0,
) -> dict[str, float]:
    """股息率 Top N → 低波动 Top top_n（与回测/矩阵归因一致）。"""
    pool: list[tuple[str, float]] = []
    for code in available:
        dy = nearest_dividend_yield(dividend_snap, code, dt)
        if dy is not None:
            pool.append((code, dy))
    pool.sort(key=lambda x: -x[1])
    top_dy = pool[:dy_pool]

    vol_ranked: list[tuple[str, float, float]] = []
    for code, dy in top_dy:
        vol = realized_volatility(quotes, dates, di, code, vol_window)
        if vol is not None:
            vol_ranked.append((code, vol, dy))
    vol_ranked.sort(key=lambda x: x[1])

    out: dict[str, float] = {}
    for i, (code, vol, dy) in enumerate(vol_ranked[:top_n]):
        # 低波优先；股息率作 tie-break
        score = round(100 - i * 3 + min(dy, 8) * 0.5, 2)
        if score >= min_score:
            out[code] = score
    return out


def _backtest_window(series: dict, dates: list[str], idx: int, lookback: int):
    window = dates[max(0, idx - lookback) : idx + 1]
    bars = [series[d] for d in window if d in series and series[d].get("close")]
    if len(bars) < lookback * 0.6:
        return None
    return bars


def momentum_backtest_score(
    series: dict,
    dates: list[str],
    idx: int,
    lookback: int,
) -> Optional[float]:
    """回测纯动量分 — 与模拟盘 _momentum_score_from_quotes 同公式(momentum_score_from_closes)。"""
    bars = _backtest_window(series, dates, idx, lookback)
    if bars is None:
        return None
    return momentum_score_from_closes([float(b["close"]) for b in bars])


def volume_stability_backtest_score(
    series: dict,
    dates: list[str],
    idx: int,
    lookback: int,
) -> Optional[float]:
    """回测量能平稳分 — 与模拟盘 _volume_stability_score_from_quotes 同公式。"""
    bars = _backtest_window(series, dates, idx, lookback)
    if bars is None:
        return None
    return volume_stability_score_from_volumes([b.get("volume") for b in bars])


def low_volatility_backtest_score(
    series: dict,
    dates: list[str],
    idx: int,
    lookback: int,
) -> Optional[float]:
    """回测低波动分 — 与 _low_volatility_score_from_quotes 同公式。"""
    bars = _backtest_window(series, dates, idx, lookback)
    if bars is None or not float(bars[-1].get("volume") or 0) > 0:
        return None
    return low_volatility_score_from_closes([float(b["close"]) for b in bars])


REVERSAL_LAG = 20          # F020:近 20 日跌幅
REVERSAL_MIN_QUALITY = 40  # 和 _select_reversal 的 SQL 一致


def reversal_backtest_score(series: dict, dates: list[str], idx: int) -> Optional[float]:
    """回测 20 日反转分 = F020(近 20 根 K 线跌了百分之几,涨了为负)。
    因子表只有最近 250 天,这里用回测行情算。按交易所涨跌幅连乘,不用收盘价直接相除:
    SQLite 的收盘价混着原始价和复权价,除权股会被当成大跌选进来。没有涨跌幅的那天才用收盘价算。
    停牌日没有 K 线,往前多取几天补足根数。"""
    bars: list[dict] = []
    for d in reversed(dates[max(0, idx - REVERSAL_LAG * 2): idx + 1]):
        bar = series.get(d)
        if bar and float(bar.get("close") or 0) > 0:
            bars.append(bar)
            if len(bars) > REVERSAL_LAG:
                break
    if len(bars) <= REVERSAL_LAG:
        return None
    nav = 1.0
    for cur, prev in zip(bars, bars[1:]):
        chg = float(cur.get("change_pct") or 0)
        nav *= 1 + chg / 100 if chg else float(cur["close"]) / float(prev["close"])
    return round((1 - nav) * 100, 4)


def load_reversal_eligible_snap(conn: sqlite3.Connection, start: str, end: str) -> dict[str, dict[str, float]]:
    """code -> {评分日: 1 可选 / 0 不可选}:质量分 ≥ 40 且没被一票否决。只取质量分非空的行(有的日子只写了半行)。"""
    snap: dict[str, dict[str, float]] = {}
    for code, d, ok in conn.execute(
        """SELECT s.code, cs.calc_date,
                  CASE WHEN cs.quality_score >= ? AND COALESCE(cs.veto_status, '') != 'exclude' THEN 1 ELSE 0 END
           FROM comprehensive_scores cs JOIN stocks s ON cs.stock_id = s.id
           WHERE cs.quality_score IS NOT NULL AND cs.calc_date BETWEEN ? AND ?""",
        (REVERSAL_MIN_QUALITY, start, end),
    ):
        snap.setdefault(code, {})[d] = float(ok)
    return snap


def dual_ma_backtest_score(
    series: dict,
    dates: list[str],
    idx: int,
) -> Optional[float]:
    """回测双均线 F031 得分 — 与 ohlcv_technical_factors._ma_crossover_filtered 对齐。"""
    if idx < 19:
        return None
    window = dates[max(0, idx - 29) : idx + 1]
    closes: list[float] = []
    highs: list[float] = []
    lows: list[float] = []
    for d in reversed(window):
        bar = series.get(d)
        if not bar:
            return None
        c = float(bar.get("close") or 0)
        if c <= 0:
            return None
        closes.append(c)
        highs.append(float(bar.get("high") or c))
        lows.append(float(bar.get("low") or c))
    if len(closes) < 20:
        return None
    from services.ohlcv_technical_factors import _ma_crossover_filtered

    sc = _ma_crossover_filtered({"closes": closes, "highs": highs, "lows": lows})
    if sc is None:
        return None
    return float(sc)


def compute_backtest_day_scores(
    *,
    strategy: str,
    quotes: dict,
    dates: list[str],
    di: int,
    dt: str,
    available: dict[str, float],
    score_snap: dict | None = None,
    industry_map: dict[str, str] | None = None,
    lookback: int = 20,
    min_score: float = 50.0,
    sector_window: int = 5,
    use_factor_scores: bool = False,
    dividend_snap: dict | None = None,
    top_n: int = 5,
    eligible_snap: dict | None = None,
) -> dict[str, float]:
    """回测单日选股得分 — 与 select_top_n 逻辑对齐。"""
    key = normalize_strategy_id(strategy)
    meta = get_meta(key)
    if not meta:
        return {}

    if meta.kind == "sector":
        return sector_rotation_day_scores(
            quotes,
            dates,
            di,
            industry_map or {},
            window=sector_window,
            min_score=min_score,
        )

    if meta.kind in ("momentum", "volume", "lowvol"):
        fn = {
            "momentum": momentum_backtest_score,
            "volume": volume_stability_backtest_score,
            "lowvol": low_volatility_backtest_score,
        }[meta.kind]
        out: dict[str, float] = {}
        for code in available:
            sc = fn(quotes.get(code, {}), dates, di, lookback)
            if sc is not None and sc >= min_score:
                out[code] = sc
        return out

    if key == "dual_ma":
        # 和模拟盘 _select_dual_ma 一致:F031 是 [-1,1] 信号,不套 0–100 的 min_score(原先套了,回测恒空仓);
        # 金叉股(≥ 0.5)里按当时已知的 V5 综合分排序(score_snap 由引擎传入),没有综合分的排在后面
        out = {}
        for code in available:
            sc = dual_ma_backtest_score(quotes.get(code, {}), dates, di)
            if sc is None or sc < 0.5:
                continue
            comp = nearest_score_snap(score_snap, code, dt) if score_snap else None
            out[code] = 1.0 + (float(comp) / 1000.0 if comp is not None else 0.0)
        return out

    if key == "reversal":
        # 和模拟盘 _select_reversal 一致:min_score 是"至少跌了百分之几";当时还没有质量分的不选
        out = {}
        for code in available:
            sc = reversal_backtest_score(quotes.get(code, {}), dates, di)
            if sc is not None and sc >= min_score and nearest_score_snap(eligible_snap or {}, code, dt):
                out[code] = sc
        return out

    if meta.kind == "turtle":
        entry = max(10, lookback)
        out = {}
        for code in available:
            sc = turtle_score(quotes.get(code, {}), dates, di, entry=entry)
            if sc is not None and sc >= min_score:
                out[code] = sc
        return out

    if meta.kind == "defensive" and dividend_snap is not None:
        return dividend_defensive_day_scores(
            available=available,
            quotes=quotes,
            dates=dates,
            di=di,
            dt=dt,
            dividend_snap=dividend_snap,
            top_n=top_n,
            min_score=min_score,
        )

    if use_factor_scores and score_snap:
        out = {}
        for code in available:
            sc = nearest_score_snap(score_snap, code, dt)
            if sc is not None and sc >= min_score:
                out[code] = sc
        return out

    return {}


def select_top_n_dicts(**kwargs) -> tuple[list[dict], str | None]:
    rows, err = select_top_n(**kwargs)
    return [r.to_dict() for r in rows], err


def select_sector_rebalance(
    conn: sqlite3.Connection | None = None,
    *,
    top_n: int = 10,
    min_score: float = 0.0,
    sector_window: int = 5,
    per_sector: int = 2,
) -> tuple[list[dict], list[str], list[str], str | None]:
    """行业轮动调仓：买入列表 + 应卖代码 + 减仓行业。"""
    external = conn is not None
    if conn is None:
        conn = sqlite3.connect(DB_PATH)
        conn.row_factory = sqlite3.Row
    try:
        rows, sell_codes, reduce_inds, err = select_sector_rotation(
            conn,
            top_n=top_n,
            window_days=sector_window,
            per_sector=per_sector,
            min_score=min_score,
        )
        if err and not rows:
            return [], sell_codes, reduce_inds, err
        return [r.to_dict() for r in rows], sell_codes, reduce_inds, None
    finally:
        if not external:
            conn.close()
