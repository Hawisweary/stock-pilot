"""只读研究:模拟盘"动量"选股打分公式各项的预测力和回测(2026-12-07)。读 ArcticDB 前复权日线,不写任何库。

    python scripts/study_momentum_formula.py

公式是 2026-12-07 拆分前的 services/strategy_selector._momentum_score_from_quotes:动量项 mom10×40、低波动项 1/(sd+0.001)×0.0035、
量能平稳项 1/(|当天量/25 日均量−1|+0.1)×12.5,加崩溃过滤。
拆分后:「动量因子」= 只看动量 10 日(带崩溃过滤)那一行;「量能平稳」策略 = 只看量能平稳那一行(打分是单调变换,排序不变)。每 5 个交易日一个截面,剔除 20 日均成交额 < 2000 万。
"""
import sys, time, numpy as np, pandas as pd
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
from services import arctic_store as st
t0 = time.time()
q = st.read_daily('2023-06-01', None, columns=['close', 'volume', 'amount'], adjust='qfq')
close = q['close'].unstack('ts_code'); vol = q['volume'].unstack('ts_code'); amt = q['amount'].unstack('ts_code')
print('load', close.shape, round(time.time()-t0, 1), 's', flush=True)
rets = close.pct_change(fill_method=None)
mom10 = rets.rolling(10, min_periods=10).sum()
mom20 = rets.rolling(20, min_periods=20).sum()
sd = rets.rolling(24, min_periods=24).std(ddof=0)
lowvol = 1 / (sd + 0.001)
vavg = vol.rolling(25, min_periods=25).mean()
vstab = 1 / ((vol / vavg - 1).abs() + 0.1)
crash = (mom20 < 0) & (mom10 < mom20)
T_mom, T_low, T_vs = mom10 * 40, lowvol * 0.0035, vstab * 12.5
score = (T_mom + T_low + T_vs + 50).where(~crash)
liquid = amt.rolling(20, min_periods=20).mean() > 2e7          # 20 日均成交额 > 2000 万,剔除流动性太差的
fwd20 = close.shift(-20) / close - 1
fwd5 = close.shift(-6) / close.shift(-1) - 1                    # 次日收盘买、持有 5 天
dates = [d for d in close.index[60:-21]]
sample = dates[::5]
def ic(x, y):
    m = x.notna() & y.notna()
    if m.sum() < 200: return np.nan
    return x[m].rank().corr(y[m].rank())
comps = {'总分(现公式)': score, '动量项 mom10': T_mom.where(~crash), '低波动项': T_low, '量能平稳项': T_vs,
         '动量 20 日': mom20, '动量 60 日': rets.rolling(60, min_periods=60).sum()}
print('\n== 各项对未来 20 日收益的 Rank IC(每 5 天一个截面,全市场 + 流动性过滤)')
for name, x in comps.items():
    s = pd.Series([ic(x.loc[d].where(liquid.loc[d]), fwd20.loc[d]) for d in sample], index=sample).dropna()
    print(f'{name:14s} 均值 {s.mean():+.4f}  IR {s.mean()/s.std():+.2f}  胜率 {(s>0).mean():.0%}  期数 {len(s)}')
print('\n== 各项的截面标准差(谁主导总分)')
d = sample[-1]
for name, x in (('动量项', T_mom), ('低波动项', T_low), ('量能平稳项', T_vs)):
    print(f'{name} {x.loc[d][liquid.loc[d]].std():.2f}')
def backtest(sig, top=10):
    rs = []
    for d in sample:
        s = sig.loc[d].where(liquid.loc[d]).dropna()
        if len(s) < top: continue
        pick = s.nlargest(top).index
        rs.append(fwd5.loc[d, pick].mean())
    r = pd.Series(rs).dropna()
    ann = (1 + r).prod() ** (52 / len(r)) - 1
    return ann, r.mean() / r.std() * np.sqrt(52), (r > 0).mean(), len(r)
mkt = pd.Series([fwd5.loc[d][liquid.loc[d]].mean() for d in sample]).dropna()
print('\n== 每 5 天调仓、等权前 10 只、不计成本(次日收盘买,持有 5 天)')
print(f'{"全市场等权(基准)":14s} 年化 {((1+mkt).prod()**(52/len(mkt))-1):+.1%}  夏普 {mkt.mean()/mkt.std()*np.sqrt(52):+.2f}')
variants = {'现公式': score, '只看动量 10 日(带崩溃过滤)': T_mom.where(~crash), '动量 20 日': mom20,
            '动量 + 低波动(去掉量能项)': (T_mom + T_low).where(~crash), '只看量能平稳': T_vs, '只看低波动': T_low,
            '动量 60 日': rets.rolling(60, min_periods=60).sum()}
for name, sig in variants.items():
    a, sh, w, n = backtest(sig)
    print(f'{name:14s} 年化 {a:+.1%}  夏普 {sh:+.2f}  胜率 {w:.0%}  期数 {n}')
print('总用时', round(time.time()-t0, 1), 's')
