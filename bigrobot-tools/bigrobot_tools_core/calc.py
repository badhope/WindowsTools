"""安全四则运算计算器：AST 白名单求值，不执行任意代码。"""
from __future__ import annotations

import ast
import math
import operator

_MAX_LEN = 200
_BIN = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_UNARY = {ast.UAdd: operator.pos, ast.USub: operator.neg}
_FUNCS = {
    "sqrt": math.sqrt, "abs": abs, "round": round, "min": min, "max": max,
    "sin": math.sin, "cos": math.cos, "tan": math.tan,
    "log": math.log, "log10": math.log10, "exp": math.exp,
    "floor": math.floor, "ceil": math.ceil,
}
_CONSTS = {"pi": math.pi, "e": math.e}


def _eval(node: ast.AST):
    if isinstance(node, ast.Expression):
        return _eval(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return node.value
    if isinstance(node, ast.Name):
        if node.id in _CONSTS:
            return _CONSTS[node.id]
        raise ValueError(f"不认识的符号：{node.id}")
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY:
        return _UNARY[type(node.op)](_eval(node.operand))
    if isinstance(node, ast.BinOp) and type(node.op) in _BIN:
        left, right = _eval(node.left), _eval(node.right)
        if isinstance(node.op, ast.Pow) and abs(right) > 1000:
            raise ValueError("指数太大，算不了")
        if isinstance(node.op, ast.Div) and right == 0:
            raise ValueError("除数不能是 0")
        result = _BIN[type(node.op)](left, right)
        if abs(result) > 1e100:
            raise ValueError("结果太大了")
        return result
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _FUNCS:
        if node.keywords:
            raise ValueError("不支持关键字参数")
        args = [_eval(a) for a in node.args]
        return _FUNCS[node.func.id](*args)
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
        tree = ast.parse(expr, mode="eval")
        value = _eval(tree)
        if isinstance(value, float):
            if math.isnan(value) or math.isinf(value):
                return {"ok": False, "error": "结果不是有效数字"}
            if abs(value - round(value)) < 1e-12:
                value = int(round(value))
            else:
                value = round(value, 10)
        return {"ok": True, "expression": expr, "result": value}
    except ValueError as exc:
        return {"ok": False, "expression": expr, "error": str(exc)}
    except ZeroDivisionError:
        return {"ok": False, "expression": expr, "error": "除数不能是 0"}
    except Exception:
        return {"ok": False, "expression": expr, "error": "表达式看不懂，检查一下括号或写法"}
