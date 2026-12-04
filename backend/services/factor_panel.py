"""技术因子向量化计算(D7 读取方迁移第 2 批 / P2 因子回算的准备)。

现在的技术因子(`ohlcv_technical_factors` + `factor_factory._compute_technical_factors`)是逐只股票、逐天算:
每只股票每天查一次最近 260 根 K 线,在"最新在前"的列表上算。全市场一天约 5300 次查询,
换 ArcticDB 后光读数据一天就要几分钟,回算 10 年(约 2900 天)根本跑不完。

这里改成全市场一次算完:输入一张长表(每只股票按自己的交易日排好),按"第几根 K 线"滚动,
一次输出所有日期的因子。**定义和现有逐股写法逐项一致**(含窗口差一、4 位小数四舍五入、
"不足 21 根不出任何因子"等细节),用 tests/test_factor_panel.py 对同一份数据逐项比对。

例外(定义有改动,P2 回算时按新版本登记):
- F023 ADX、F031 均线金叉 + ADX 门控:现有 `_adx` 在"最新在前"的列表上从前往后算,等于把时间倒过来,
  "前一日收盘"取成了后一天,平滑从新往旧推,最后取的是 260 根窗口里最早那一段 → 反映的不是当前趋势强度。
  这里用标准 Wilder ADX(14)(时间正序,TR / ±DM 用 alpha=1/14 的递推平滑)。版本记为 v2
- F029 / F030 融资余额变化:数据在 SQLite eastmoney_margin,这里不算

输入列:code、trade_date、close(复权价)、open、high、low、volume,可选 turnover(%)、px_scale。
除 F028(WQ Alpha#12,用价格差)外,其余因子对复权基准不敏感(比值、收益、相关)。px_scale = 当天原始价 / 复权价,
给了就把 F028 的价格差换成当天价格口径 —— 否则以"最新一天"为基准的前复权价每次除权都会改写历史 F028。
open / high / low 缺失或为 0 时按收盘价(同 load_quote_panel 的 `r[2] or r[1]`);volume 缺失按 0。
"""
from __future__ import annotations

import numpy as np
import pandas as pd

MIN_BARS = 21          # 不足 21 根 K 线不出任何技术因子(compute_ohlcv_factors / _compute_technical_factors)
LOOKBACK = 260         # load_quote_panel 的窗口;下面只有振幅(120)、换手(20)直接受窗口影响
ADX_VERSION = "v2"

FACTOR_IDS = ["F009", "F010", "F011", "F012", "F013", "F014", "F016", "F017", "F018", "F019", "F020", "F021",
              "F022", "F023", "F024", "F025", "F026", "F027", "F028", "F031"]


def _round(x: pd.Series, nd: int) -> pd.Series:
    """Python round() 的逐个结果(银行家舍入作用在二进制浮点上),和逐股写法完全一致。"""
    return x.map(lambda v: round(float(v), nd) if pd.notna(v) else np.nan)


class _G:
    """按股票分组、按行(第几根 K 线)滚动的小工具。"""

    def __init__(self, df: pd.DataFrame):
        self.code = df["code"].to_numpy()
        self.g = df.groupby("code", sort=False)
        self.pos = self.g.cumcount().to_numpy()          # 这只股票的第几根(0 起)
        self.n = np.minimum(self.pos + 1, LOOKBACK)        # 当天 load_quote_panel 能拿到的根数

    def shift(self, s: pd.Series, k: int) -> pd.Series:
        return s.groupby(self.code, sort=False).shift(k)

    def roll(self, s: pd.Series, w: int, fn: str) -> pd.Series:
        r = s.groupby(self.code, sort=False).rolling(w, min_periods=w)
        out = getattr(r, fn)()
        return out.reset_index(level=0, drop=True).sort_index()


def _momentum(G: _G, c: pd.Series, lag: int) -> pd.Series:
    prev = G.shift(c, lag)
    v = (c / prev - 1) * 100
    v[(G.n <= lag) | ~(prev > 0)] = np.nan
    return _round(v, 4)


def _volatility(G: _G, c: pd.Series, w: int) -> pd.Series:
    r = c / G.shift(c, 1) - 1                               # 第 k 根相对前一根
    v = -np.sqrt(G.roll(r * r, w - 1, "mean")) * 100        # 最近 w-1 个收益(原写法 range(window - 1))
    v[G.n <= w] = np.nan
    return _round(v, 4)


def _corr(G: _G, x: pd.Series, y: pd.Series, w: int) -> pd.Series:
    mx, my = G.roll(x, w, "mean"), G.roll(y, w, "mean")
    sxy = G.roll(x * y, w, "sum") - w * mx * my
    sxx = G.roll(x * x, w, "sum") - w * mx * mx
    syy = G.roll(y * y, w, "sum") - w * my * my
    dx, dy = np.sqrt(sxx.clip(lower=0)), np.sqrt(syy.clip(lower=0))
    v = sxy / (dx * dy)
    # 窗口内全相同(如连续涨停)原写法精确得 0 → 空;平方和公式会剩舍入误差,直接按"最大 = 最小"判
    flat_x = G.roll(x, w, "max") == G.roll(x, w, "min")
    flat_y = G.roll(y, w, "max") == G.roll(y, w, "min")
    v[flat_x | flat_y | (dx < 1e-12) | (dy < 1e-12) | (G.n < w)] = np.nan
    return _round(v, 4)


def _wilder_adx(G: _G, h: pd.Series, l: pd.Series, c: pd.Series, period: int = 14) -> pd.Series:
    """标准 Wilder ADX(时间正序)。前 2×period 根不出值。"""
    pc, ph, pl = G.shift(c, 1), G.shift(h, 1), G.shift(l, 1)
    tr = pd.concat([h - l, (h - pc).abs(), (l - pc).abs()], axis=1).max(axis=1, skipna=False)
    up, down = h - ph, pl - l
    pdm = up.where((up > down) & (up > 0), 0.0)
    mdm = down.where((down > up) & (down > 0), 0.0)
    a = 1.0 / period

    def ew(s):
        return s.groupby(G.code, sort=False).transform(lambda x: x.ewm(alpha=a, adjust=False).mean())

    trs, pds, mds = ew(tr), ew(pdm), ew(mdm)
    pdi, mdi = 100 * pds / trs, 100 * mds / trs
    dx = (100 * (pdi - mdi).abs() / (pdi + mdi)).replace([np.inf, -np.inf], np.nan)
    adx = ew(dx)
    adx[G.pos < 2 * period] = np.nan
    return adx.round(4)


def compute_panel(df: pd.DataFrame) -> pd.DataFrame:
    """长表 → 每 (code, trade_date) 一行的技术因子;不足 21 根的行整行为空。输入不用预先排序。"""
    d = df.sort_values(["code", "trade_date"], kind="mergesort").reset_index(drop=True)
    d = d[d["close"].notna()].reset_index(drop=True)
    G = _G(d)
    c = d["close"].astype(float)
    o = d["open"].where(d["open"].fillna(0) != 0, c).astype(float)
    h = d["high"].where(d["high"].fillna(0) != 0, c).astype(float)
    lo = d["low"].where(d["low"].fillna(0) != 0, c).astype(float)
    v = d["volume"].fillna(0).astype(float)
    out = pd.DataFrame({"code": d["code"], "trade_date": d["trade_date"]})

    for fid, lag in (("F009", 20), ("F016", 60), ("F017", 120), ("F018", 250)):
        out[fid] = _momentum(G, c, lag)
    for fid, lag in (("F019", 5), ("F020", 20)):
        out[fid] = _round(-_momentum(G, c, lag), 4)
    for fid, w in (("F010", 20), ("F021", 5), ("F022", 60)):
        out[fid] = _volatility(G, c, w)

    s5, s20 = G.roll(v, 5, "sum"), G.roll(v, 20, "sum")
    vr = (s5 / 5) / (s20 / 20)
    vr[(G.n < 20) | ~(s20 > 0)] = np.nan
    out["F011"] = _round(vr, 4)

    out["F024"] = _corr(G, c, v, 5)
    out["F025"] = _corr(G, c, v, 20)
    out["F027"] = _round(-_corr(G, o, v, 10), 4)
    out.loc[G.n < 11, "F027"] = np.nan

    # 振幅标准差:最近 min(120, n) 根里 close>0 的 (h-l)/c,总体标准差 × 100,至少 10 个
    amp = ((h - lo) / c).where(c > 0)
    m = np.minimum(G.n, 120)
    amp_cnt = G.roll(amp.notna().astype(float), 120, "sum")
    a1 = G.roll(amp.fillna(0), 120, "sum")
    a2 = G.roll(amp.fillna(0) ** 2, 120, "sum")
    if (m < 120).any():  # 不足 120 根时窗口是全部历史
        cs = amp.notna().astype(float).groupby(G.code, sort=False).cumsum()
        c1 = amp.fillna(0).groupby(G.code, sort=False).cumsum()
        c2 = (amp.fillna(0) ** 2).groupby(G.code, sort=False).cumsum()
        short = m < 120
        amp_cnt[short], a1[short], a2[short] = cs[short], c1[short], c2[short]
    mean = a1 / amp_cnt
    std = np.sqrt((a2 / amp_cnt - mean * mean).clip(lower=0)) * 100
    std[(m < 10) | (amp_cnt < 10)] = np.nan
    out["F026"] = _round(std, 4)

    dv, dc = v - G.shift(v, 1), c - G.shift(c, 1)
    if "px_scale" in d.columns:  # F028 用价格差,换成"当天价格"口径,历史值不随以后的除权变化
        dc = dc * d["px_scale"].astype(float)
    out["F028"] = _round(np.sign(dv) * (-dc), 4)
    out.loc[G.n < 3, "F028"] = np.nan

    # RSI(14):最近 14 个差分,平均涨 / 平均跌;跌为 0 → 100;round 2
    diff = c - G.shift(c, 1)
    ag = G.roll(diff.clip(lower=0), 14, "mean")
    al = G.roll((-diff).clip(lower=0), 14, "mean")
    rsi = 100 - 100 / (1 + ag / al)
    rsi[al == 0] = 100.0
    out["F012"] = _round(rsi, 2)

    ma5, ma20 = G.roll(c, 5, "mean"), G.roll(c, 20, "mean")
    out["F013"] = np.where(ma5 > ma20, 1.0, -1.0)

    # 换手调整:最近 min(20, n) 根里换手 > 0 的,至少 5 个;最新那个 / 均值
    if "turnover" in d.columns:
        t = d["turnover"].astype(float).where(d["turnover"].astype(float) > 0)
        tc = G.roll(t.notna().astype(float), 20, "sum")
        ts = G.roll(t.fillna(0), 20, "sum")
        short = G.n < 20
        if short.any():
            tc[short] = t.notna().astype(float).groupby(G.code, sort=False).cumsum()[short]
            ts[short] = t.fillna(0).groupby(G.code, sort=False).cumsum()[short]
        last_pos = t.groupby(G.code, sort=False).ffill()     # 窗口里最新的一个正换手
        ta = last_pos / (ts / tc)
        ta[(tc < 5) | ~(ts > 0)] = np.nan
        out["F014"] = _round(ta, 4)
    else:
        out["F014"] = np.nan

    adx = _wilder_adx(G, h, lo, c, 14)
    out["F023"] = adx
    f031 = np.where(ma5 > ma20 * 1.005, 1.0, np.where(ma5 < ma20 * 0.995, -1.0, 0.0))
    f031 = pd.Series(f031, index=out.index)
    f031[adx.isna() | (adx < 20)] = 0.0
    out["F031"] = f031

    out.loc[G.n < MIN_BARS, FACTOR_IDS] = np.nan
    return out[["code", "trade_date", *FACTOR_IDS]]
