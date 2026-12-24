import pytest

from services.cn_exchange import em_secid, exchange, prefixed


@pytest.mark.parametrize("c,ex,p,s", [
    ("600519", "SH", "sh600519", "1.600519"), ("688981", "SH", "sh688981", "1.688981"), ("900901", "SH", "sh900901", "1.900901"),
    ("000001", "SZ", "sz000001", "0.000001"), ("300750", "SZ", "sz300750", "0.300750"),
    ("920982", "BJ", "bj920982", "0.920982"), ("830001", "BJ", "bj830001", "0.830001"), ("430047", "BJ", "bj430047", "0.430047")])
def test_exchange(c, ex, p, s):
    assert (exchange(c), prefixed(c), em_secid(c)) == (ex, p, s)


def test_callers_agree():
    from api.realtime import _tencent_prefix
    from services import eastmoney_adapter, margin_fetcher, push2_adapter
    from services.announcement_fetch import _cninfo_column
    from services.arctic_store import to_ts_codes
    from services.data_processor import to_exchange_code

    for c in ("600519", "000001", "300750", "920982", "830001"):
        assert eastmoney_adapter._to_secid(c) == push2_adapter._to_secid(c) == margin_fetcher._to_secid(c) == em_secid(c)
        assert _tencent_prefix(c) == prefixed(c) and to_exchange_code(c) == exchange(c) + c
        assert to_ts_codes([c]) == [f"{c}.{exchange(c)}"]
    assert _cninfo_column("920982") == "bj" and to_exchange_code("AAPL") == "SHAAPL"


def test_long_short_nav_not_inflated():
    from services.factor_metrics import compute_long_short_curve

    pairs = [{"code": str(i), "factor": i, "ret": 10.0 if i >= 8 else 0.0} for i in range(10)]
    sec = [{"date": f"2026-01-{d:02d}", "pairs": pairs} for d in range(1, 21)]
    r = compute_long_short_curve(sec, forward_days=20)
    assert r["total_return_pct"] == pytest.approx(10, abs=0.2)                       # 20 天里只赚到一个 10%,不是 1.1^20
