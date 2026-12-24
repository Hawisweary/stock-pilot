"""研究脚本共用取数:在临时行情库上从头跑一遍,核对股票池、历史行业、清洗、信号日。"""
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from services import arctic_store as st
from services import cn_reference as ref
from services import study_inputs as si
from services.research_clean import PoolRules

DAYS = pd.bdate_range("2022-01-03", periods=700)
CODES = [f"{600000 + i}.SH" for i in range(60)]
ST_CODE, NEW_CODE, THIN_CODE, MOVED = CODES[1], CODES[2], CODES[3], CODES[4]


@pytest.fixture(scope="module")
def inputs(tmp_path_factory):
    lib = st.get_library(st.LIB_CN, uri=f"lmdb://{tmp_path_factory.mktemp('q') / 'arctic'}?map_size=1GB")
    rng = np.random.default_rng(1)
    td = [d.strftime("%Y%m%d") for d in DAYS]
    daily, basic = [], []
    for j, c in enumerate(CODES):
        k = 500 if c == NEW_CODE else 0
        px = 10 * np.exp(np.cumsum(rng.normal(0, 0.02, len(DAYS))))[k:]
        n = len(px)
        daily.append(pd.DataFrame({"ts_code": c, "trade_date": td[k:], "open": px, "high": px, "low": px, "close": px, "pre_close": px,
                                   "change": 0.0, "pct_chg": 0.0, "vol": 100.0, "amount": 1.0 if c == THIN_CODE else 2000.0 - j}))
        basic.append(pd.DataFrame({"ts_code": c, "trade_date": td[k:], "total_mv": 1e5 * (1 + j) * np.ones(n), "pe_ttm": 10.0 + j}))
    daily, basic = pd.concat(daily), pd.concat(basic)
    st.write_days(st.DAILY, st.from_tushare_daily(daily), lib)
    st.write_days(st.ADJ, st.from_tushare_adj(daily[["ts_code", "trade_date"]].assign(adj_factor=1.0)), lib)
    st.write_days(st.BASIC, st.from_tushare_basic(basic), lib)
    nat = pd.NaT
    lib.write(ref.NAMECHANGE, pd.DataFrame({"ts_code": [ST_CODE], "name": ["*ST甲"], "start_date": [DAYS[550]], "end_date": [DAYS[600]], "is_st": [True]}))
    m = [(c, "银行" if i % 2 else "电子", nat, nat) for i, c in enumerate(CODES[:-1]) if c != MOVED]
    m += [(MOVED, "电子", nat, DAYS[580]), (MOVED, "银行", DAYS[580], nat)]
    lib.write(ref.SW_MEMBER, pd.DataFrame([{"ts_code": c, "src": "SW2021", "l1_name": n, "l2_name": n, "in_date": a, "out_date": b}
                                           for c, n, a, b in m]).astype({"in_date": "datetime64[ns]", "out_date": "datetime64[ns]"}))
    mp = pytest.MonkeyPatch()
    cur = pd.Series({c[:6]: "食品饮料" for c in CODES})
    mp.setattr(si, "current_industry", lambda: (cur, cur.eq("钢铁")))
    yield si.load(str(DAYS[540].date()), None, step=20, basic=("total_mv", "pe_ttm"), lib=lib)
    mp.undo()


def test_dates_leave_room_for_forward_returns(inputs):
    d = [str(x.date()) for x in DAYS]
    assert inputs.dates == d[540:640][::20]                                          # 最后一个信号日之后至少还有 60 个交易日
    assert si.signal_dates(d, d[0], d[100], 50) == [d[0], d[50], d[100]]


def test_pool(inputs):
    m, d = inputs.pool.mask, inputs.dates
    assert list(m.index) == d and list(m.columns) == list(inputs.close.columns)
    assert m[ST_CODE[:6]].tolist() == [True, False, False, False, True]                # 第 550–600 天是 *ST
    assert not m[NEW_CODE[:6]].any() and not m[THIN_CODE[:6]].any()
    assert inputs.meta["pool_rules"]["version"] == PoolRules().version


def test_industry_is_as_of_day_with_fallback(inputs):
    before, after = inputs.industry(inputs.dates[0]), inputs.industry(inputs.dates[-1])
    assert before[MOVED[:6]] == "电子" and after[MOVED[:6]] == "银行"
    assert before[CODES[-1][:6]] == "食品饮料"                                         # 没有历史记录:用现在的分类


def test_clean_ignores_outlier_and_pool_outsiders(inputs):
    rng = np.random.default_rng(3)
    raw = pd.DataFrame(rng.normal(size=inputs.pool.mask.shape), index=inputs.dates, columns=inputs.pool.mask.columns)
    a = inputs.clean(raw)
    raw2 = raw.copy()
    raw2[NEW_CODE[:6]] = 1e9
    pd.testing.assert_frame_equal(a, inputs.clean(raw2))
    raw3 = raw.copy()
    raw3[CODES[10][:6]] = 1e9
    assert inputs.clean(raw3).abs().max().max() < 10                                 # 一个离谱值不会把别人压成 0
    n = inputs.clean(raw, neutral=True)
    ok = n.iloc[0].notna()
    assert abs(np.corrcoef(n.iloc[0][ok], inputs.log_mv.iloc[0][ok])[0, 1]) < 1e-6


def test_quality_composite_needs_three_metrics(inputs):
    import quality_factor_study as q

    rng = np.random.default_rng(5)
    p = {m: pd.DataFrame(rng.normal(size=inputs.pool.mask.shape), index=inputs.dates, columns=inputs.pool.mask.columns) for m in q.METRICS}
    a, b = CODES[10][:6], CODES[11][:6]
    for m in q.METRICS[:3]:
        p[m][a] = np.nan
    for m in q.METRICS[:2]:
        p[m][b] = np.nan
    c = q.composite(p, inputs)
    assert c[a].isna().all() and c[b].notna().all() and c[NEW_CODE[:6]].isna().all()


def test_scripts_do_not_roll_their_own_pool():
    root = Path(__file__).resolve().parents[1] / "scripts"
    for f in ("quality_factor_study", "master_rules_study", "screen_filters_study", "v5_dim_d15", "v5_variants_study", "momentum_d15"):
        src = (root / f"{f}.py").read_text(encoding="utf-8")
        assert "study_inputs import load" in src, f
        assert not re.search(r"namechange|industry_sw|quantile\(0\.20?\)\]", src), f
