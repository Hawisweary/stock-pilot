"""参数扫描:各组共用一次读进来的数据;扫描外不缓存。"""
from services import backtest_engine as be


def test_scan_shares_loads(monkeypatch):
    loads = []

    def fake_run(**kw):
        data = be._memo(("quotes",), lambda: loads.append(1) or {"x": 1})
        return {"total_return_pct": kw["top_n"], "sharpe": kw["min_score"], "max_drawdown_pct": 0, "_d": data}

    monkeypatch.setattr(be, "run_backtest", fake_run)
    r = be.run_parameter_scan(top_n_list=[3, 5], min_score_list=[45, 50, 55])
    assert len(r["results"]) == 6 and len(loads) == 1          # 6 组只读一次
    assert be._SCAN_MEMO.get() is None                          # 扫描结束就清掉
    be._memo(("quotes",), lambda: loads.append(1))
    assert len(loads) == 2                                      # 扫描外照常每次读
