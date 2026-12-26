"""安全四则运算计算器：基于 simpleeval 的 AST 白名单求值（不再手写解析器）。"""
from __future__ import annotations

import ast
import math
import operator

from simpleeval import DEFAULT_OPERATORS, SimpleEval

_MAX_LEN = 200
_MAX_RESULT = 1e100
_MAX_EXPONENT = 1000
_FUNCS = {
    "sqrt": math.sqrt, "abs": abs, "round": round, "min": min, "max": max,
    "sin": math.sin, "cos": math.cos, "tan": math.tan,
    "log": math.log, "log10": math.log10, "exp": math.exp,
    "floor": math.floor, "ceil": math.ceil,
}
_NAMES = {"pi": math.pi, "e": math.e}


def _safe_pow(a, b):
    if abs(b) > _MAX_EXPONENT:
        raise ValueError("指数太大，算不了")
    return operator.pow(a, b)


# 只保留四则/整除/取模/幂/正负号，避免比较、位运算等把布尔或奇怪结果带进来。
_OPERATORS = {
    k: v for k, v in DEFAULT_OPERATORS.items()
    if k in (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.FloorDiv, ast.Mod, ast.Pow, ast.UAdd, ast.USub)
}
_OPERATORS[ast.Pow] = _safe_pow


def _format(value):
    if isinstance(value, bool) or isinstance(value, complex):
        raise ValueError("结果不是有效数字")
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            raise ValueError("结果不是有效数字")
        if abs(value) > _MAX_RESULT:
            raise ValueError("结果太大了")
        if abs(value - round(value)) < 1e-12:
            return int(round(value))
        return round(value, 10)
    if isinstance(value, int):
        if abs(value) > _MAX_RESULT:
            raise ValueError("结果太大了")
        return value
    raise ValueError("表达式里只能放数字、括号和常见数学运算")


def calculate(expression: str) -> dict:
    expr = str(expression or "").strip()
    if not expr:
        return {"ok": False, "error": "表达式为空"}
    if len(expr) > _MAX_LEN:
        return {"ok": False, "error": "表达式太长了，控制在 200 字以内"}
    expr = (expr.replace("×", "*").replace("÷", "/").replace("（", "(").replace("）", ")")
                .replace("，", ",").replace("^", "**"))
    try:
        evaluator = SimpleEval(names=dict(_NAMES), functions=dict(_FUNCS), operators=dict(_OPERATORS))
        value = _format(evaluator.eval(expr))
        return {"ok": True, "expression": expr, "result": value}
    except ZeroDivisionError:
        return {"ok": False, "expression": expr, "error": "除数不能是 0"}
    except ValueError as exc:
        msg = str(exc)
        if msg in ("指数太大，算不了", "结果太大了", "结果不是有效数字",
                   "表达式里只能放数字、括号和常见数学运算"):
            return {"ok": False, "expression": expr, "error": msg}
        return {"ok": False, "expression": expr, "error": "表达式看不懂，检查一下括号或写法"}
    except Exception:
        return {"ok": False, "expression": expr, "error": "表达式看不懂，检查一下括号或写法"}
