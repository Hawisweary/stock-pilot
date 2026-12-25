"""美股研究池(D1):成分区间、改名归并、代码复用、拼接原始文件、原始价还原、复权、写 ArcticDB。不联网。"""
from __future__ import annotations

import os
import sys

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import scripts.arctic_import_us as imp  # noqa: E402
from services import arctic_store as st  # noqa: E402
from services import us_universe as uu  # noqa: E402

# fja 风格:每次成分变动一行
COMPONENTS = pd.DataFrame({
    "date": ["2015-06-01", "2016-03-01", "2017-05-01", "2018-02-01", "2019-01-02"],
    "tickers": [
        "AAA,OLD,IR,ZZZ,FX",
        "AAA,OLD,IR,ZZZ,FX",
        "AAA,NEW,IR,ZZZ,FX",       # OLD → NEW 改名
        "AAA,NEW,IR,TT,FX",        # ZZZ 调出;老 IR 改名 TT、新 IR 同日接手代码(IR 不断)
        "AAA,NEW,IR,TT,FX,QQQ",
    ],
})


@pytest.fixture
def rules(monkeypatch):
    monkeypatch.setattr(uu, "RENAMES", [("OLD", "NEW", "2017-05-01"), ("ZZZ", "ZNEW", "2019-06-01"),
                                        ("FX", "FY", "2018-06-01"), ("FY", "FX", "2018-09-01")])
    monkeypatch.setattr(uu, "IDENTITY_RULES", [("IR", "2018-02-01", "TT"), ("AAA", "2016-06-01", "AAA@X")])
    monkeypatch.setattr(uu, "POST_FJA_CHANGES", [("2019-03-01", "BBB", "QQQ")])
    monkeypatch.setattr(uu, "DATA_TICKERS", {"AAA@X": ["AXX"]})


def test_member_intervals_end_is_day_before_next_row():
    m = uu.member_intervals(COMPONENTS, since="2015-01-01")
    z = m[m.ticker == "ZZZ"].iloc[0]
    assert (z.start, z.end) == ("2015-06-01", "2018-01-31")
    assert m[m.ticker == "AAA"].iloc[0].end is None


def test_resolve_chain_cycle_and_rules(rules):
    assert uu.resolve("OLD", "2015-06-01") == "NEW"
    assert uu.resolve("FX", "2015-06-01") == "FX"     # FX → FY → FX(同一家公司改回原代码)
    assert uu.resolve("FY", "2018-06-01") == "FX"
    assert uu.resolve("IR", "2015-06-01") == "TT"
    assert uu.resolve("IR", "2018-02-01") == "IR"
    assert uu.resolve("ZZZ", "2015-06-01") == "ZNEW"  # 调出后才改代码


def test_build_universe(rules):
    u = uu.build_universe(COMPONENTS, since="2015-01-01")
    row = {i: r for i, r in zip(u.instrument, u.itertuples())}
    assert row["NEW"].member_ticker == "OLD,NEW" and row["NEW"].start == "2015-06-01" and row["NEW"].end is None
    assert row["TT"].member_ticker == "IR,TT" and row["TT"].start == "2015-06-01"
    assert row["IR"].start == "2018-02-01"
    assert (row["AAA@X"].start, row["AAA@X"].end) == ("2015-06-01", "2016-05-31")   # 按复用日切开
    assert row["AAA"].start == "2016-06-01"
    assert row["QQQ"].end == "2019-02-28" and row["BBB"].start == "2019-03-01"       # fja 之后的变动
    assert uu.rename_successors_outside(u) == ["FY", "ZNEW"]
    assert uu.members_on(u, "2019-03-01") == ["AAA", "BBB", "FX", "IR", "NEW", "TT"]
    w = uu.ticker_windows(u)
    assert w["NEW"] == [("NEW", None), ("OLD", "2017-04-30")]
    assert w["TT"] == [("TT", None)]                 # 归过来的老 IR 不用(现在的 IR 是另一家)
    assert w["AAA@X"] == [("AXX", None)]
    assert w["FX"] == [("FX", None)]


def test_post_fja_remove_unknown(rules, monkeypatch):
    monkeypatch.setattr(uu, "POST_FJA_CHANGES", [("2019-03-01", None, "NOPE")])
    with pytest.raises(ValueError):
        uu.build_universe(COMPONENTS, since="2015-01-01")


# ── 原始文件 → ArcticDB ──────────────────────────────────────────────


def _yf(dates, close, splits=None, divs=None):
    """造一份 yfinance 文件:close 传原始成交价,这里按之后的拆股调整成 yfinance 的样子。"""
    n = len(dates)
    sp = np.ones(n) if splits is None else np.asarray(splits, float)
    dv = np.zeros(n) if divs is None else np.asarray(divs, float)
    fut = np.cumprod(sp[::-1])[::-1] / sp
    raw = np.asarray(close, float)
    adjc = raw / fut
    # Yahoo 复权收盘:按之后的分红乘 (1 − 分红/前收)
    mult = np.ones(n)
    for i in range(1, n):
        if dv[i] > 0:
            mult[:i] *= 1 - dv[i] / raw[i - 1]
    return pd.DataFrame({"ticker": "X", "Date": pd.to_datetime(dates), "Open": adjc, "High": adjc * 1.01,
                         "Low": adjc * 0.99, "Close": adjc, "Adj Close": adjc * mult, "Volume": 1000.0 * fut,
                         "Dividends": dv / fut, "Stock Splits": np.where(sp == 1, 0.0, sp)})


def _tiingo(dates, close):
    c = np.asarray(close, float)
    return pd.DataFrame({"ticker": "X", "date": [f"{d}T00:00:00.000Z" for d in dates], "open": c, "high": c,
                         "low": c, "close": c, "volume": 500.0, "adjClose": c, "adjOpen": c, "adjHigh": c,
                         "adjLow": c, "adjVolume": 500.0, "divCash": 0.0, "splitFactor": 1.0})


@pytest.fixture
def staging(tmp_path, rules):
    s = tmp_path / "us"
    (s / "sp500").mkdir(parents=True)
    COMPONENTS.to_csv(s / "sp500" / "components.csv", index=False)
    (s / "prices_yf").mkdir()
    (s / "prices_tiingo").mkdir()
    days = pd.bdate_range("2015-06-01", "2019-06-28")
    ds = [f"{d:%Y-%m-%d}" for d in days]
    n = len(ds)
    base = np.linspace(100, 120, n)
    # AAA:一次 2:1 拆股 + 一次分红
    sp = np.ones(n)
    sp[300] = 2.0
    raw = base.copy()
    raw[300:] /= 2
    dv = np.zeros(n)
    dv[500] = 1.0
    _yf(ds, raw, sp, dv).to_parquet(s / "prices_yf" / "AAA.parquet")
    # NEW 的 yfinance 只从改名日开始;旧代码 OLD 在 Tiingo 有改名前的历史,还多出改名后别家复用的数据
    cut = ds.index("2017-05-01")
    _yf(ds[cut:], base[cut:]).to_parquet(s / "prices_yf" / "NEW.parquet")
    _tiingo(ds[:cut] + ds[cut + 50:], np.r_[base[:cut], base[cut + 50:] * 3]).to_parquet(s / "prices_tiingo" / "OLD.parquet")
    # IR:yfinance 的 IR 是 2018 年起的新公司;TT 的 yfinance 有全部历史
    _yf(ds, base).to_parquet(s / "prices_yf" / "TT.parquet")
    _yf(ds[ds.index("2017-01-03"):], base[ds.index("2017-01-03"):] / 2).to_parquet(s / "prices_yf" / "IR.parquet")
    # ZZZ:yfinance 文件是复用代码的别家(2019 年才有)→ 不重叠,丢弃;改名后的 ZNEW 有全部历史
    _yf(ds[-60:], base[-60:]).to_parquet(s / "prices_yf" / "ZZZ.parquet")
    _yf(ds, base).to_parquet(s / "prices_yf" / "ZNEW.parquet")
    _yf(ds, base).to_parquet(s / "prices_yf" / "FX.parquet")
    bad = _yf(ds, base)
    bad.loc[5, "Close"] = 1e8   # 坏行
    bad.to_parquet(s / "prices_yf" / "QQQ.parquet")
    _yf(ds[-90:], base[-90:]).to_parquet(s / "prices_yf" / "BBB.parquet")
    _tiingo(ds[:200], base[:200]).to_parquet(s / "prices_tiingo" / "AXX.parquet")
    return s


def test_build_and_write(staging):
    b = imp.build(staging)
    inst = b["instruments"].set_index("instrument")
    assert inst.loc["NEW", "status"] == "full"
    assert inst.loc["NEW", "sources"] == "tiingo:OLD,yf:NEW"
    assert "丢弃" not in inst.loc["NEW", "notes"]   # 改名后的 OLD 数据在窗口外,直接截掉
    sp = imp.json.loads(inst.loc["NEW", "splices"])
    assert len(sp) == 1 and abs(sp[0]["ratio"] - 1) < 0.01
    assert inst.loc["ZNEW", "status"] == "full" and "yf:ZZZ" not in inst.loc["ZNEW", "sources"]
    assert "丢弃和在册区间不重叠的数据段" in inst.loc["ZNEW", "notes"]
    assert inst.loc["TT", "sources"] == "yf:TT"
    assert "去掉坏行 1" in inst.loc["QQQ", "notes"]
    assert inst.loc["AAA@X", "sources"] == "tiingo:AXX"
    assert inst.loc["BBB", "status"] == "full"

    d = b["daily"]
    aaa = d.xs("AAA", level="ts_code")
    assert aaa["close"].iloc[0] == pytest.approx(100.0)            # 原始价还原
    assert aaa["split"].iloc[300] == 2.0
    assert aaa["volume"].iloc[0] == pytest.approx(1000.0)          # 量还原成当时股数
    assert aaa["dividend"].iloc[500] == pytest.approx(1.0)

    rec = imp.reconcile_adj(b["adj"], d)
    assert rec["over_tol"] == 0

    lib = st.get_library(st.LIB_US, uri="mem://us_test")
    imp.write(b, lib, uri="mem://us_test", snapshot_name="s1")
    assert imp.check(lib) == 0
    hfq = st.read_daily(codes=["aaa"], adjust="hfq", lib=lib)
    r = hfq["close"].pct_change()
    assert abs(r.iloc[300]) < 0.01                                 # 拆股日后复权价连续
    assert "s1" in lib.list_snapshots()


def test_load_yf_raw_roundtrip(tmp_path):
    ds = [f"{d:%Y-%m-%d}" for d in pd.bdate_range("2020-01-01", periods=10)]
    raw = np.array([400, 404, 408, 102, 103, 104, 105, 106, 107, 108.0])
    sp = np.ones(10)
    sp[3] = 4
    p = tmp_path / "x.parquet"
    _yf(ds, raw, sp).to_parquet(p)
    d = imp.load_yf(p)
    assert np.allclose(d["close"].to_numpy(), raw)
    f = imp.adj_factor(d)
    assert f.iloc[3] == pytest.approx(4.0)


def test_same_ticker_prefers_tiingo(tmp_path):
    """同一代码两源都有的日子用 Tiingo:yfinance 会把分拆悄悄折进历史价(HWM)、把换股比例记成拆股(AVB)。"""
    s = tmp_path / "us"
    (s / "prices_yf").mkdir(parents=True)
    (s / "prices_tiingo").mkdir()
    ds = [f"{d:%Y-%m-%d}" for d in pd.bdate_range("2020-01-01", periods=40)]
    px = np.linspace(20, 24, 40)
    yf = px.copy()
    yf[:20] /= 1.304                                   # 分拆前整段被缩小,却没有拆股记录
    _yf(ds, yf).to_parquet(s / "prices_yf" / "HHH.parquet")
    _tiingo(ds[5:], px[5:]).to_parquet(s / "prices_tiingo" / "HHH.parquet")
    df, _ = imp.assemble("HHH", [("HHH", None)], [("2020-01-01", None)], s)
    assert set(df["src"].iloc[5:]) == {"tiingo:HHH"} and set(df["src"].iloc[:5]) == {"yf:HHH"}
    assert np.allclose(df["close"].iloc[5:].to_numpy(), px[5:])


def test_drop_stale_rows():
    """无成交、价格照抄前收的行去掉;有分红 / 拆股的、真有成交的保留。"""
    idx = pd.to_datetime(["2020-01-02", "2020-01-03", "2020-01-06", "2020-01-07", "2020-01-08"])
    d = pd.DataFrame({"open": [10, 10, 10, 10.5, 10.5], "high": [10.2, 10, 10, 10.6, 10.5],
                      "low": [9.8, 10, 10, 10.4, 10.5], "close": [10, 10, 10, 10.5, 10.5],
                      "volume": [1e6, 1, 0, 2e5, 0], "dividend": [0, 0, 0.3, 0, 0], "split": 1.0}, index=idx)
    out = imp.drop_stale(d)
    assert list(out.index.strftime("%m-%d")) == ["01-02", "01-06", "01-07"]


def test_yf_spinoff_double_count_fixed(tmp_path):
    """分拆日同时记了拆股和分红:分红清零,后复权涨跌只剩真实的;不管来自哪个数据源。"""
    idx = pd.to_datetime(["2016-06-30", "2016-07-01", "2016-07-05"])
    raw = pd.DataFrame({"Date": idx, "Open": 1.0, "High": 1.0, "Low": 1.0, "Close": [68.0, 68.77, 71.28], "Adj Close": 1.0, "Volume": 1e6,
                        "Dividends": [0, 0, 24.56], "Stock Splits": [0, 0, 1.319]})
    (tmp_path / "prices_yf").mkdir()
    (tmp_path / "prices_tiingo").mkdir()
    raw.to_parquet(tmp_path / "prices_yf" / "DHR.parquet")
    df, notes = imp.assemble("DHR", [("DHR", None)], [("2016-01-01", None)], tmp_path)
    adj = df["close"] * imp.adj_factor(df)
    assert adj.iloc[-1] / adj.iloc[-2] - 1 == pytest.approx(71.28 / 68.77 - 1) and "分拆记录错误" in notes[-1]


def test_reimport_keeps_appended_rows(staging, monkeypatch):
    """重导要保住每日追加的行,收益率接得上;差别只列真变了的股票;重导两次结果一样。"""
    uri = "mem://us_graft"
    lib = st.get_library(st.LIB_US, uri=uri)
    imp.write(imp.build(staging), lib, uri=uri)
    f0 = lib.read(st.ADJ).data["adj_factor"]
    day = pd.Timestamp("2019-07-01")
    key = pd.MultiIndex.from_tuples([(day, "AAA"), (day, "QQQ")], names=st.INDEX)
    row = pd.DataFrame([[62.0] * 4 + [9.0, 0.0, 1.0], [121.0] * 4 + [9.0, 0.0, 1.0]], index=key, columns=imp.COLS)
    fl = [f0.xs(c, level=1).iloc[-1] for c in ("AAA", "QQQ")]
    lib.append(st.DAILY, row)
    lib.append(st.ADJ, pd.DataFrame({"adj_factor": fl}, index=key))
    hist = st.read_daily(codes=["AAA"], adjust="hfq", lib=lib)["close"].pct_change()
    # AAA 的分红记录被更正:前面的复权因子变了,接上的那天收益率不变
    src = staging / "prices_yf" / "AAA.parquet"
    raw = pd.read_parquet(src)
    raw.loc[500, "Dividends"] = 0.0
    raw.to_parquet(src)
    b = imp.graft(imp.build(staging), lib)
    assert b["grafted"] == {"rows": 2, "days": 1, "lost": []}
    d = imp.diff(b, lib)
    assert d["adj_changed"] == ["AAA"] and d["daily_changed"] == ["AAA"] and not d["only_new"] and not d["only_old"]
    assert d["rows"][0] == d["rows"][1]
    imp.write(b, lib, uri=uri)
    new = st.read_daily(codes=["AAA"], adjust="hfq", lib=lib)["close"].pct_change()
    assert new.iloc[-1] == pytest.approx(hist.iloc[-1]) and new.iloc[500] != pytest.approx(hist.iloc[500])
    assert imp.check(lib) == 0
    again = imp.diff(imp.graft(imp.build(staging), lib), lib)
    assert not again["adj_changed"] and not again["daily_changed"]


def test_bbt_is_truist():
    """BB&T 2019-12 改名 Truist(TFC);现在的 BBT 是另一家公司,不能混。"""
    assert uu.resolve("BBT", "2016-01-04") == "TFC"


def test_event_fixes_apply_to_tiingo_and_only_when_wrong(tmp_path):
    for d in ("prices_yf", "prices_tiingo"):
        (tmp_path / d).mkdir()
    ds = ["2023-09-28", "2023-09-29", "2023-10-02"]
    k = _tiingo(ds, [59.0, 59.51, 52.5])
    k.loc[2, ["splitFactor", "divCash"]] = [1.065, 3.67]
    k.to_parquet(tmp_path / "prices_tiingo" / "K.parquet")
    df, _ = imp.assemble("K", [("K", None)], [("2016-01-01", None)], tmp_path)
    adj = df["close"] * imp.adj_factor(df)
    assert adj.iloc[-1] / adj.iloc[-2] == pytest.approx(52.5 * 1.065 / 59.51)
    # 换了数据源、比例已经是对的:不再动
    v = _tiingo(["2015-08-17", "2015-08-18"], [68.5, 59.8])
    v.loc[1, "splitFactor"] = 1.142
    v.to_parquet(tmp_path / "prices_tiingo" / "VTR.parquet")
    df, notes = imp.assemble("VTR", [("VTR", None)], [("2015-01-01", None)], tmp_path)
    assert df["split"].iloc[-1] == 1.142 and not notes
