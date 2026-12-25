"""表达式静态检查:偷看未来、单位、名单;再用真正的 qlib 计算核对"通过的公式确实不受未来数据影响"。"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from services.expr_check import check, require, to_qlib


@pytest.mark.parametrize("f,back", [
    ("$close/Ref($close, 20)-1", 20), ("Corr($close/Ref($close,1), Log($volume+1), 10)", 10),
    ("Std($close/Ref($close,1)-1, 20)", 20), ("($vwap*$volume-$amount)/$amount", 0),
    ("If($close>$open, 1, -1)", 0), ("Mean($close, 5)/Mean(Ref($close, 3), 10)-1", 12),
    ("Rank($close, 60)", 59), ("Greater($open,$close)/$close", 0), ("Delta($volume, 3)/Mean($volume, 3)", 3),
    ("(($close-$open)/$open)**2", 0), ("Count($close>Ref($close,1), 20)/20", 20), ("-1*Var($change, 10)", 9)])
def test_good(f, back):
    r = check(f)
    assert r.ok and not r.warnings, (r.errors, r.warnings)
    assert r.lookback == back


@pytest.mark.parametrize("f,msg", [
    ("Ref($close,-20)/$close-1", "未来 20 天"), ("Ref(Ref($close,-5),10)/$close", "未来 5 天"),
    ("Corr(Ref($close,-1), $close, 10)", "未来 1 天"), ("Ref($close, 0)/$close", "第一天"),
    ("Mean($close, 0)/$close", "窗口要大于 0"), ("Mean($close, -5)", "窗口要大于 0"), ("Delta($close,-3)/$close", "窗口要大于 0"),
    ("Ref($close, $volume)", "整数常数"), ("Mean($close, 2.5)", "整数常数"), ("Mean($close, 5000)", "太长"),
    ("$close-$volume", "单位不同"), ("If($close>$volume, 1, 0)", "单位不同"), ("Greater($amount,$close)", "单位不同"),
    ("Foo($close, 3)", "不认识的算子"), ("$roe/2", "没有字段"), ("close/2", "不认识的名字"), ("P($$roe_q)", "财务字段"),
    ("__import__('os').system('x')", "双下划线"), ("open('x').read()", "只能写成"), ("[x for x in $close]", "不支持的写法"),
    ("Mean($close)", "2 个参数"), ("$close <", "写法有误"), ("1+2", "两边都是常数"), ("3", "没有用到任何字段"),
    ("$close/0*1 if 1 else 2", "不支持的写法"), ("Quantile($close, 5, 3)", "0 到 1")])
def test_bad(f, msg):
    r = check(f)
    assert not r.ok and any(msg in e for e in r.errors), r.errors
    with pytest.raises(ValueError):
        require(f)


def test_unit_warning_and_extra_field():
    assert "价格" in check("Mean($close, 5)").warnings[0] and not check("Mean($close, 5)", need_pure=False).warnings
    assert check("$main_in/$amount", extra_fields={"main_in": (1, 0)}).ok


def test_old_expression_factors():
    old = ["Std($adj_close, 5) / Mean($adj_close, 5)", "Mean($adj_close, 10) - Mean($adj_close, 5)",
           "Mean($adj_close, 5) / Mean($adj_close, 20) - 1", "Delta($volume, 3) / Mean($volume, 3)", "Mean($adj_close, 5)"]
    r = [check(to_qlib(f)) for f in old]
    assert all(x.ok for x in r)
    assert [bool(x.warnings) for x in r] == [False, True, False, False, True]     # 两个是价格,股票之间不能比
    assert to_qlib("$close/$adj_close") == "($close/$factor)/$close"
    assert to_qlib("Rank($adj_close)") == "CSRank($close)" and check("CSRank($close)").ok


def test_cross_section_ops():
    assert not check("CSRank($close)").warnings and "价格" in check("$close-IndMean($close)").warnings[0]
    assert check("Mean(Neutral($close/Ref($close, 20)-1), 5)").lookback == 24
    assert not check("CSRank(Ref($close, -5))").ok and not check("IndRank($close, 5)").ok and not check("CSZ(3)+$close").ok


# ── 和 qlib 真算的结果核对 ──

def _write(root, close, volume):
    d = pd.bdate_range("2024-01-01", periods=len(close))
    (root / "calendars").mkdir(parents=True), (root / "instruments").mkdir()
    (root / "calendars/day.txt").write_text("\n".join(x.strftime("%Y-%m-%d") for x in d) + "\n")
    (root / "instruments/all.txt").write_text(f"SH600000\t{d[0].date()}\t{d[-1].date()}\n")
    f = root / "features/sh600000"
    f.mkdir(parents=True)
    for k, v in {"close": close, "open": close * 0.99, "high": close * 1.02, "low": close * 0.98, "volume": volume,
                 "amount": close * volume, "vwap": close}.items():
        np.hstack([[0], v]).astype("<f4").tofile(f / f"{k}.day.bin")
    return d


def _random(rng, depth=3):
    """随机拼公式,故意混进 Ref 负数。"""
    if depth == 0 or rng.random() < 0.15:
        return str(rng.choice(["$close", "$open", "$high", "$volume", "$vwap"]))
    a, b, n = _random(rng, depth - 1), _random(rng, depth - 1), int(rng.integers(2, 8))
    return str(rng.choice([f"Ref({a},{n})", f"Ref({a},{-n})", f"Mean({a},{n})", f"Std({a},{n})", f"Max({a},{n})", f"Delta({a},{n})",
                           f"Corr({a},{b},{n})", f"({a})/({b})", f"({a})*({b})", f"Slope({a},{n})", f"EMA({a},{n})", f"Abs({a})"]))


def test_static_agrees_with_qlib(tmp_path):
    """同一段行情,只把最后 10 天改掉:检查通过的公式,改动日之前的值必须一点不变。"""
    qlib = pytest.importorskip("qlib")
    from qlib.data import D

    rng = np.random.default_rng(11)
    n, cut = 80, 70
    px, vol = 10 * np.cumprod(1 + rng.normal(0, 0.02, n)), rng.uniform(1e5, 9e5, n)
    p2, v2 = px.copy(), vol.copy()
    p2[cut:] *= rng.uniform(1.5, 3, n - cut)
    v2[cut:] *= rng.uniform(2, 5, n - cut)
    fs = [f for f in dict.fromkeys(_random(rng) for _ in range(160)) if "(" in f]
    got = {}
    for k, (p, v) in {"a": (px, vol), "b": (p2, v2)}.items():
        d = _write(tmp_path / k, p, v)
        qlib.init(provider_uri=str(tmp_path / k), region="cn", kernels=1, expression_cache=None, dataset_cache=None)
        got[k] = D.features(["SH600000"], fs, d[0], d[-1]).droplevel(0).to_numpy()[:cut]
    moved = ~np.isclose(got["a"], got["b"], rtol=1e-5, atol=1e-6, equal_nan=True).all(axis=0)
    future = np.array([any("未来" in e for e in check(f, need_pure=False).errors) for f in fs])
    assert moved.sum() > 20 and (~future).sum() > 40                                 # 两种都抽到足够多
    assert not (moved & ~future).any(), [f for f, x in zip(fs, moved & ~future) if x]
