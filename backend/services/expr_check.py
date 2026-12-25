"""qlib 表达式的静态检查(决策表第 12 条、D16 第 3 条):算之前先拦下偷看未来和单位不通的公式。

    from services.expr_check import check
    r = check("Corr($close/Ref($close,1), $volume, 20)")
    r.ok / r.errors / r.warnings / r.lookback / r.unit

查三件事:
  时间   每个节点相对当天的偏移 φ:字段 0,Ref(x, N) = φ(x) − N,其余取最大。任何节点 φ > 0 就拒绝
         (Ref(Ref(x, −5), 10) 也拒绝:外层滞后救不回来的写法不留口子)。窗口必须是正整数常数
         —— qlib 的 N = 0 是"从数据第一天累计",结果随起始日变,一并拒绝
  单位   价格 = 元/股,成交量 = 股,成交额 = 元。加减、比较、取大小两边单位要相同(常数不限);乘除自动换算
  名单   只认下面列出的算子和字段,其它一律拒绝;不执行任何代码

拦不住的:财务事后更正、事后才知道的成分股 / 行业、公告时间 —— 这些靠 research_clean 按当时的数据取。
"""
from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Optional

Unit = Optional[tuple]                      # (元, 股) 的幂;None = 常数,和什么都能加减
NONE, PRICE, SHARE, YUAN = (0, 0), (1, -1), (0, 1), (1, 0)
MAX_WINDOW = 1000

FIELDS: dict[str, tuple] = {
    **dict.fromkeys(("open", "high", "low", "close", "vwap"), PRICE), "volume": SHARE, "amount": YUAN,
    **dict.fromkeys(("change", "factor", "limit_up", "limit_down", "limit_up_open", "limit_down_open"), NONE)}

CROSS_PURE = {"CSRank", "CSZ", "IndRank", "Neutral"}   # 自定义算子(services/qlib_ops.py):和当天其他股票比,结果没有单位
CROSS_SAME = {"IndMean"}                              # 行业平均,单位不变
SAME_1 = {"Abs"} | CROSS_SAME                            # 单位不变
PURE_1 = {"Sign", "Log", "Not"} | CROSS_PURE             # 结果没有单位
PAIR = {"Greater": "same", "Less": "same", "Gt": "bool", "Ge": "bool", "Lt": "bool", "Le": "bool", "Eq": "bool", "Ne": "bool",
        "And": "bool", "Or": "bool", "Add": "same", "Sub": "same", "Mul": "mul", "Div": "div"}
ROLL_SAME = {"Mean", "Sum", "Std", "Max", "Min", "Med", "Mad", "Slope", "Resi", "WMA", "EMA", "Delta"}
ROLL_PURE = {"Skew", "Kurt", "IdxMax", "IdxMin", "Rank", "Count", "Rsquare"}
OPS = sorted(SAME_1 | PURE_1 | set(PAIR) | ROLL_SAME | ROLL_PURE | {"Var", "Quantile", "Corr", "Cov", "Ref", "If", "Power"})

_BIN = {ast.Add: "same", ast.Sub: "same", ast.Mult: "mul", ast.Div: "div", ast.BitAnd: "bool", ast.BitOr: "bool"}
_FIELD = re.compile(r"(\$\$?)([A-Za-z_][A-Za-z0-9_]*)")


@dataclass
class Result:
    formula: str
    errors: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    lookback: int = 0                       # 当天的值最多用到几天以前
    unit: str = ""

    @property
    def ok(self) -> bool:
        return not self.errors


@dataclass
class _N:
    unit: Unit
    shift: int = 0                          # φ
    back: int = 0
    const: Optional[float] = None


class _Bad(ValueError):
    pass


def check(formula: str, extra_fields: Optional[dict[str, tuple]] = None, need_pure: bool = True) -> Result:
    """extra_fields:额外字段 {名: 单位}。need_pure:结果带单位时提醒(带单位的值不能在股票之间比大小)。"""
    r = Result(formula)
    fields = {**FIELDS, **(extra_fields or {})}
    try:
        if "__" in formula or len(formula) > 2000:
            raise _Bad("公式太长或含有双下划线")
        if "$$" in formula:
            raise _Bad("财务字段不用 $$ 写法,用 $fin_ 开头的字段(要导出时加 --fin)")
        tree = ast.parse(_FIELD.sub(r"F__\2", formula.strip()), mode="eval").body
        n = _walk(tree, fields, r)
        r.lookback, r.unit = n.back, _name(n.unit)
        if n.const is not None:
            r.errors.append("公式里没有用到任何字段")
        elif need_pure and n.unit not in (None, NONE):
            r.warnings.append(f"结果的单位是「{r.unit}」,股票之间不能直接比大小;除以价格或均量再用")
    except _Bad as e:
        r.errors.append(str(e))
    except (SyntaxError, RecursionError, MemoryError) as e:
        r.errors.append(f"写法有误:{getattr(e, 'msg', None) or type(e).__name__}")
    r.errors = list(dict.fromkeys(r.errors))
    return r


def require(formula: str, **kw) -> Result:
    """不合格就抛 ValueError(给要直接拿去算的地方用)。"""
    r = check(formula, **kw)
    if not r.ok:
        raise ValueError(f"表达式没通过检查:{'; '.join(r.errors)} —— {formula}")
    return r


# ── 语法树 ──

def _walk(t: ast.AST, fields: dict, r: Result) -> _N:
    if isinstance(t, ast.Constant) and type(t.value) in (int, float):
        return _N(None, const=float(t.value))
    if isinstance(t, ast.Name):
        if not t.id.startswith("F__"):
            raise _Bad(f"不认识的名字 {t.id}(字段要带 $)")
        k = t.id[3:]
        if k not in fields:
            raise _Bad(f"没有字段 ${k}")
        return _N(tuple(fields[k]))
    if isinstance(t, ast.UnaryOp) and isinstance(t.op, (ast.USub, ast.UAdd)):
        a = _walk(t.operand, fields, r)
        sign = -1 if isinstance(t.op, ast.USub) else 1
        return _N(a.unit, a.shift, a.back, None if a.const is None else sign * a.const)
    if isinstance(t, ast.BinOp):
        if isinstance(t.op, ast.Pow):
            return _power(_walk(t.left, fields, r), _walk(t.right, fields, r))
        if type(t.op) not in _BIN:
            raise _Bad(f"不支持的运算 {type(t.op).__name__}")
        return _pair(_BIN[type(t.op)], _walk(t.left, fields, r), _walk(t.right, fields, r), ast.unparse(t), r)
    if isinstance(t, ast.Compare):
        if len(t.ops) != 1 or not isinstance(t.ops[0], (ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.Eq, ast.NotEq)):
            raise _Bad("比较一次只能写两个数;多个条件用 And / Or 连接")
        return _pair("bool", _walk(t.left, fields, r), _walk(t.comparators[0], fields, r), ast.unparse(t), r)
    if isinstance(t, ast.Call):
        return _call(t, fields, r)
    raise _Bad(f"不支持的写法 {type(t).__name__}")


def _call(t: ast.Call, fields: dict, r: Result) -> _N:
    if not isinstance(t.func, ast.Name) or t.keywords or any(isinstance(a, ast.Starred) for a in t.args):
        raise _Bad("只能写成 算子(参数, 参数)")
    f = t.func.id
    if f not in OPS:
        raise _Bad(f"不认识的算子 {f}")
    a = [_walk(x, fields, r) for x in t.args]
    want = 1 if f in SAME_1 | PURE_1 else 3 if f in {"Quantile", "Corr", "Cov", "If"} else 2
    if len(a) != want:
        raise _Bad(f"{f} 要 {want} 个参数,给了 {len(a)} 个")
    src = ast.unparse(t)
    if f in SAME_1 | PURE_1:
        _series(f, a[0])
        return _N(a[0].unit if f in SAME_1 else NONE, a[0].shift, a[0].back)
    if f in PAIR:
        return _pair(PAIR[f], a[0], a[1], src, r)
    if f == "Power":
        return _power(*a)
    if f == "If":
        _series("If", a[0])
        x = _N(None) if a[1].const is not None and a[2].const is not None else _pair("same", a[1], a[2], src, r)
        return _N(x.unit, max(a[0].shift, x.shift), max(a[0].back, x.back))
    if f == "Ref":
        _series(f, a[0])
        n = _int(a[1], f)
        if n == 0:
            raise _Bad("Ref(x, 0) 取的是数据第一天的值,不是当天")
        if n < 0:
            r.errors.append(f"用到了未来 {a[0].shift - n} 天的数据:{_show(src)}")
        return _N(a[0].unit, a[0].shift - n, max(0, a[0].back + n))
    # 滚动窗口
    ser = a[:2] if f in {"Corr", "Cov"} else a[:1]
    for x in ser:
        _series(f, x)
    w = a[2] if f in {"Corr", "Cov"} else a[1]
    if f == "EMA" and w.const is not None and 0 < w.const < 1:
        n = int(13.8 / w.const)                          # 权重降到百万分之一
    else:
        n = _int(w, f)
        if n <= 0:
            raise _Bad(f"{f} 的窗口要大于 0(0 在 qlib 里是从数据第一天累计,结果随起始日变)")
        if n > MAX_WINDOW:
            raise _Bad(f"{f} 的窗口 {n} 太长,最多 {MAX_WINDOW}")
    if f == "Quantile" and not (a[2].const is not None and 0 <= a[2].const <= 1):
        raise _Bad("Quantile 第三个参数要是 0 到 1 的常数")
    u = {"Var": lambda: _mul(ser[0].unit, ser[0].unit), "Cov": lambda: _mul(ser[0].unit, ser[1].unit), "Corr": lambda: NONE,
         "Quantile": lambda: ser[0].unit}.get(f, lambda: ser[0].unit if f in ROLL_SAME else NONE)()
    span = n if f == "Delta" else n - 1
    if f == "EMA" and w.const >= 1:
        span = 10 * n                                    # 指数加权没有硬边界
    return _N(u, max(x.shift for x in ser), max(x.back for x in ser) + span)


def _pair(kind: str, a: _N, b: _N, src: str, r: Result) -> _N:
    s, k = max(a.shift, b.shift), max(a.back, b.back)
    if a.const is not None and b.const is not None:
        x, y = a.const, b.const
        if kind == "mul":
            return _N(None, const=x * y)
        if kind == "div":
            if y == 0:
                raise _Bad("除以 0")
            return _N(None, const=x / y)
        raise _Bad(f"两边都是常数:{_show(src)}")
    if kind in ("mul", "div"):
        return _N(_mul(a.unit, b.unit, 1 if kind == "mul" else -1), s, k)
    if None not in (a.unit, b.unit) and a.unit != b.unit:
        r.errors.append(f"单位不同({_name(a.unit)} 和 {_name(b.unit)})不能加减或比较:{_show(src)}")
    return _N(NONE if kind == "bool" else a.unit if a.unit is not None else b.unit, s, k)


def _power(a: _N, b: _N) -> _N:
    if b.const is None:
        raise _Bad("乘方的次数要是常数")
    if a.const is not None:
        raise _Bad("乘方的底数不能是常数")
    p = Fraction(b.const).limit_denominator(100)
    return _N(None if a.unit is None else tuple(x * p for x in a.unit), a.shift, a.back)


def _mul(a: Unit, b: Unit, sign: int = 1) -> tuple:
    return tuple(x + sign * y for x, y in zip(a or NONE, b or NONE))


def _series(f: str, x: _N) -> None:
    if x.const is not None:
        raise _Bad(f"{f} 的第一个参数不能是常数")


def _int(x: _N, f: str) -> int:
    if x.const is None or x.const != int(x.const):
        raise _Bad(f"{f} 的天数要是整数常数")
    return int(x.const)


def _show(src: str) -> str:
    s = src.replace("F__", "$")
    return s if len(s) <= 60 else s[:57] + "…"


def _name(u: Unit) -> str:
    return {None: "常数", NONE: "无", PRICE: "价格", SHARE: "股数", YUAN: "金额"}.get(u) or f"元^{u[0]}·股^{u[1]}"


# ── 现有表达式因子(factor_expression 的写法)→ qlib 写法 ──

def to_qlib(formula: str) -> str:
    """$adj_close → $close(导出的 $close 就是复权价)。$close 在旧引擎里是不复权价,对应 $close/$factor。
    差别:旧引擎的 Std 除以 n,qlib 除以 n−1;旧引擎的 Rank(x) 是当天全市场排名(0–100),
    换成自定义算子 CSRank(x)(当天股票池内排名,0–1);qlib 自己的 Rank(x, n) 是单只股票和自己过去 n 天比。"""
    out = re.sub(r"\bRank\(", "CSRank(", formula).replace("$adj_close", "\0")
    out = re.sub(r"\$(close|open|high|low)\b", r"($\1/$factor)", out)
    return re.sub(r"\$volume\b", "($volume*$factor)", out).replace("\0", "$close")
