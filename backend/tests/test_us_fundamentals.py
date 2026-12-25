"""SEC 财报 → 当时能看到的数(D1 第二批):过去 12 个月、首次公布、申报次日可用、拆股口径。"""
import numpy as np
import pandas as pd
import pytest

from services import us_fundamentals as uf
from services import us_sec


def _f(rows, tag="NetIncomeLoss", space="us-gaap", unit="USD"):
    return {"facts": {space: {tag: {"units": {unit: [dict(zip(("start", "end", "val", "filed", "form"), r)) for r in rows]}}}}}


Y18 = ("2018-01-01", "2018-12-31", 100, "2019-02-20", "10-K")
NI = [Y18, ("2018-01-01", "2018-03-31", 20, "2018-05-01", "10-Q"), ("2019-01-01", "2019-03-31", 35, "2019-05-02", "10-Q"),
      ("2018-01-01", "2018-03-31", 999, "2019-05-02", "10-Q"),                                    # 重述:不用
      ("2018-04-01", "2018-06-30", 22, "2018-08-01", "10-Q"), ("2018-01-01", "2018-06-30", 42, "2018-08-01", "10-Q"),
      ("2019-04-01", "2019-06-30", 40, "2019-08-05", "10-Q"), ("2019-01-01", "2019-06-30", 75, "2019-08-05", "10-Q")]


def test_ttm_first_reported():
    t = uf.ttm(uf._rows([_f(NI)], ["NetIncomeLoss"])).set_index("end")["val"]
    assert t["2018-12-31"] == 100 and t["2019-03-31"] == 100 + 35 - 20 and t["2019-06-30"] == 100 + 75 - 42


def test_asof_next_day_and_stale():
    t = uf.ttm(uf._rows([_f(NI)], ["NetIncomeLoss"]))
    d = pd.to_datetime(["2019-02-20", "2019-02-21", "2019-05-02", "2019-05-03", "2020-06-01"])
    v = uf.asof(t, d)
    assert np.isnan(v[0]) and v[1] == 100 and v[2] == 100 and v[3] == 115 and np.isnan(v[4])     # 申报当天不能用;过期作废


def test_late_old_period_does_not_replace_new():
    t = pd.DataFrame({"end": pd.to_datetime(["2019-06-30", "2018-12-31"]), "val": [2.0, 1.0], "known": pd.to_datetime(["2019-08-01", "2019-09-01"])})
    assert uf.asof(t, pd.to_datetime(["2019-10-01"]))[0] == 2.0


def test_tag_switch_and_predecessor():
    old = _f([("2017-01-01", "2017-12-31", 50, "2018-02-01", "10-K")], "SalesRevenueNet")
    new = _f([("2018-01-01", "2018-12-31", 60, "2019-02-01", "10-K")], "Revenues")
    t = uf.ttm(uf._rows([new, old], uf.FLOWS["rev"]))
    assert t["val"].tolist() == [50, 60] and uf.yoy(t)["val"].tolist() == [50]


def test_shares_split_basis():
    days = pd.bdate_range("2018-01-01", "2020-12-31")
    split = pd.Series(1.0, days)
    split["2020-08-31"], split["2019-06-03"] = 4.0, 1.319                                       # 后一个是分拆子公司,不改股数
    f = _f([(None, "2020-07-20", 100e6, "2020-07-31", "10-Q"), (None, "2020-10-16", 398e6, "2020-10-30", "10-K")], "EntityCommonStockSharesOutstanding", "dei", "shares")
    s = uf.shares([f], split)[0]
    assert s["val"].tolist() == [400e6, 398e6]


def test_shares_sources_and_unit_errors():
    split, d = pd.Series(1.0, pd.bdate_range("2018-01-01", "2020-12-31")), pd.to_datetime(["2020-03-02"])
    cover = lambda v: _f([(None, "2020-01-31", v, "2020-02-10", "10-K")], "EntityCommonStockSharesOutstanding", "dei", "shares")  # noqa: E731
    dil = lambda v: _f([("2019-10-01", "2019-12-31", v, "2020-02-10", "10-K")], "WeightedAverageNumberOfDilutedSharesOutstanding", unit="shares")  # noqa: E731
    bs = _f([(None, "2019-12-31", 690e6, "2020-02-10", "10-K")], "CommonStockSharesOutstanding", unit="shares")
    get = lambda *fs: uf.company(list(fs), split, d)["sh"][0]  # noqa: E731
    assert get(cover(1262e6), dil(1.274e6)) == 1262e6                 # 摊薄股数单位错了一千倍:封面照用
    assert get(cover(300e6), dil(700e6)) == 700e6                     # 封面只有一类股票:用摊薄股数
    assert get(cover(290e12), dil(292e6)) == 292e6                    # 封面股数多写了一百万倍:用摊薄股数
    assert get(bs) == 690e6 and get(cover(500e6), bs) == 500e6


def test_factors_math_and_financials_excluded():
    d, c = pd.to_datetime(["2020-01-02"]), ["A", "BANK"]
    one = lambda v: pd.DataFrame([[v, v]], d, c, dtype=float)  # noqa: E731
    raw = {k: one(v) for k, v in dict(ni=10, ni_1y=8, rev=100, rev_1y=80, cfo=15, capex=5, gp=np.nan, cogs=60, eq=50, assets=200, assets_1y=160, sh=10, sh_1y=8).items()}
    f = uf.factors(raw, one(20.0), pd.Series({"A": 3571, "BANK": 6021}))
    a = {k: v.iloc[0]["A"] for k, v in f.items()}
    assert set(f) == set(uf.FACTORS)
    assert a["UF01"] == 0.05 and a["UF05"] == 0.05 and a["UF07"] == 0.2 and a["UF08"] == pytest.approx(-0.025) and a["UF09"] == 0.25 and a["UF12"] == 0.25
    assert np.isnan(f["UF07"].iloc[0]["BANK"]) and f["UF01"].iloc[0]["BANK"] == 0.05


def test_ep_within_industry():
    d, c = pd.to_datetime(["2020-01-02", "2020-01-03"]), [f"S{i}" for i in range(8)]
    raw = {k: pd.DataFrame(1.0, d, c) for k in ("ni", "ni_1y", "rev", "rev_1y", "cfo", "capex", "gp", "cogs", "eq", "assets", "assets_1y", "sh", "sh_1y")}
    raw["ni"] = pd.DataFrame([range(8), range(8)], d, c, dtype=float)
    raw["ni"].iloc[1, 0] = np.nan
    f = uf.factors(raw, pd.DataFrame(1.0, d, c), pd.Series({x: 2834 if i < 5 else 7372 for i, x in enumerate(c)}))["UF15"]
    assert f.iloc[0, :5].tolist() == [-2, -1, 0, 1, 2]                 # 减去同行业中位数
    assert f.iloc[0, 5:].isna().all() and f.iloc[1].isna().all()      # 不到 5 家不比


def test_client_retries_404_403_and_ua(monkeypatch, tmp_path):
    n = []

    def fetch(url):
        n.append(url)
        if len(n) < 3:
            raise TimeoutError("太慢")
        return 200, b"{}"

    c = us_sec.Client("x a@b", fetch=fetch, sleep=lambda s: None)
    assert c.get("u") == b"{}" and len(n) == 3
    assert us_sec.Client("x a@b", fetch=lambda u: (404, b""), sleep=lambda s: None).get("u") is None
    k = []
    with pytest.raises(RuntimeError, match="403"):
        us_sec.Client("x a@b", fetch=lambda u: (k.append(1), (403, b""))[1], sleep=lambda s: None).get("u")
    assert len(k) == 1
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    with pytest.raises(RuntimeError, match="SEC_USER_AGENT"):
        us_sec.user_agent(tmp_path / "none")
    m = us_sec.cik_map(["AAPL", "SE", "XX@OLD", "SBNY", "DIS"], b'{"0":{"ticker":"AAPL","cik_str":320193},"1":{"ticker":"SE","cik_str":1},"2":{"ticker":"DIS","cik_str":1744489},"3":{"ticker":"SBNY","cik_str":9}}')
    assert m == {"AAPL": [320193], "SE": [1373835], "DIS": [1744489, 1001039]}
