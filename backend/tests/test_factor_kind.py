"""因子种类:基础因子和派生因子分开(P2)。"""
import sqlite3

from services.factor_factory import BUILTIN_FACTORS
from services.factor_ids import factor_kind, list_factors


def test_kind_rules():
    assert factor_kind("F002", "基本面") == "score" and factor_kind("F015", "AI") == "score"
    assert factor_kind("F009", "动量") == "base" and factor_kind("F031", "趋势") == "base"
    assert factor_kind("F016", "合成") == "composite"        # 撞号清理前的库:按类别认,不算基础
    assert factor_kind("F903", "正交") == "composite"
    assert factor_kind("F009_N", "中性化") == "neutral" and factor_kind("F009_N") == "neutral"
    assert factor_kind("F910", "表达式") == "expression" and factor_kind("CF_1", "自定义") == "expression"
    assert factor_kind("F950", "没见过的类别") == "expression"


def test_list_factors_filters_base():
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE factor_registry (id INTEGER PRIMARY KEY, factor_id TEXT, name TEXT, category TEXT, formula TEXT)")
    conn.executemany("INSERT INTO factor_registry (factor_id,name,category,formula) VALUES (?,?,?,?)",
                     list(BUILTIN_FACTORS) + [("F900", "tech_multi_equal", "合成", "{}"), ("F009_N", "x", "中性化", "{}")])
    base = [r["factor_id"] for r in list_factors(conn, "base")]
    assert base == [f"F{i:03d}" for i in range(9, 32) if i != 15]
    assert len(list_factors(conn)) == len(BUILTIN_FACTORS) + 2
