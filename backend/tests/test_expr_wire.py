"""公式检查接进因子页的校验 / 生成,以及自动找因子的模板。"""
import random

import pytest

from services.factor_expression import validate_expression


@pytest.mark.parametrize("f", ["Ref($adj_close, -5)", "Delta($adj_close, 0 - 3)", "$adj_close + $volume", "Mean($volume, 0)"])
def test_rejected(f):
    r = validate_expression(f)
    assert r["valid"] is False and r["error"]


def test_warnings_and_lookback():
    ok = validate_expression("Rank(Delta($adj_close, 20) / Ref($adj_close, 20))")
    assert ok["valid"] and ok["warnings"] == [] and ok["lookback"] == 20
    assert "单位" in validate_expression("Rank(Delta($adj_close, 1))")["warnings"][0]
    assert any("复权" in w for w in validate_expression("($high - $low) / $adj_close")["warnings"])
    assert validate_expression("F001*0.5 + F002*0.5")["valid"]


def test_search_templates_all_clean():
    from services.factor_gp import _random_formula

    rng = random.Random(0)
    fs = {_random_formula(rng) for _ in range(500)}
    assert len(fs) > 40
    for f in fs:
        r = validate_expression(f)
        assert r["valid"] and r["warnings"] == [], (f, r)
        assert validate_expression(f"-({f})")["valid"]                               # 方向为负时这样注册
