"""常用单位换算：基于 Pint 的单位库与量纲校验（不再手写换算表）。

支持长度、重量、面积、体积、速度、数据量、时间与温度，中文别名映射到 Pint 单位。
"""
from __future__ import annotations

import math

import pint

_UREG = pint.UnitRegistry()
for _definition in (
    "jin = 0.5 * kilogram",
    "liang = 0.05 * kilogram",
    "mu = (2000 / 3) * meter ** 2",
    "li = 500 * meter",
    "chi = (1 / 3) * meter",
    "cun = (1 / 30) * meter",
):
    _UREG.define(_definition)

# 归一化单位名 -> (展示用量纲, Pint 单位表达式)
_UNITS: dict[str, tuple[str, str]] = {
    # 长度
    "mm": ("length", "mm"), "毫米": ("length", "mm"),
    "cm": ("length", "cm"), "厘米": ("length", "cm"),
    "m": ("length", "m"), "米": ("length", "m"),
    "km": ("length", "km"), "千米": ("length", "km"), "公里": ("length", "km"),
    "inch": ("length", "inch"), "英寸": ("length", "inch"),
    "ft": ("length", "ft"), "英尺": ("length", "ft"),
    "yd": ("length", "yd"), "码": ("length", "yd"),
    "mile": ("length", "mile"), "英里": ("length", "mile"),
    "里": ("length", "li"), "尺": ("length", "chi"), "寸": ("length", "cun"),
    # 重量
    "mg": ("mass", "mg"), "毫克": ("mass", "mg"),
    "g": ("mass", "g"), "克": ("mass", "g"),
    "kg": ("mass", "kg"), "公斤": ("mass", "kg"), "千克": ("mass", "kg"),
    "t": ("mass", "tonne"), "吨": ("mass", "tonne"),
    "斤": ("mass", "jin"), "两": ("mass", "liang"),
    "lb": ("mass", "lb"), "磅": ("mass", "lb"),
    "oz": ("mass", "oz"), "盎司": ("mass", "oz"),
    # 面积
    "cm2": ("area", "cm**2"), "平方厘米": ("area", "cm**2"),
    "m2": ("area", "m**2"), "平方米": ("area", "m**2"),
    "km2": ("area", "km**2"), "平方公里": ("area", "km**2"),
    "亩": ("area", "mu"), "hectare": ("area", "hectare"), "公顷": ("area", "hectare"),
    # 体积
    "ml": ("volume", "ml"), "毫升": ("volume", "ml"),
    "l": ("volume", "L"), "升": ("volume", "L"),
    "m3": ("volume", "m**3"), "立方米": ("volume", "m**3"),
    "gallon": ("volume", "gallon"), "加仑": ("volume", "gallon"),
    # 速度
    "m/s": ("speed", "m/s"), "米每秒": ("speed", "m/s"),
    "km/h": ("speed", "km/h"), "kph": ("speed", "km/h"), "公里每小时": ("speed", "km/h"),
    "mph": ("speed", "mph"),
    "knot": ("speed", "knot"), "节": ("speed", "knot"),
    # 数据量（沿用 1024 进制）
    "b": ("data", "byte"), "字节": ("data", "byte"),
    "kb": ("data", "KiB"), "千字节": ("data", "KiB"),
    "mb": ("data", "MiB"), "兆字节": ("data", "MiB"),
    "gb": ("data", "GiB"), "吉字节": ("data", "GiB"),
    "tb": ("data", "TiB"), "太字节": ("data", "TiB"),
    # 时间
    "ms": ("time", "ms"), "毫秒": ("time", "ms"),
    "s": ("time", "s"), "秒": ("time", "s"),
    "min": ("time", "min"), "分钟": ("time", "min"),
    "h": ("time", "h"), "小时": ("time", "h"),
    "day": ("time", "day"), "天": ("time", "day"),
    # 温度
    "c": ("temperature", "degC"), "℃": ("temperature", "degC"), "摄氏度": ("temperature", "degC"),
    "f": ("temperature", "degF"), "℉": ("temperature", "degF"), "华氏度": ("temperature", "degF"),
    "k": ("temperature", "kelvin"), "开尔文": ("temperature", "kelvin"),
}


def _norm(unit: str) -> str:
    u = str(unit or "").strip()
    return u.lower() if u.isascii() else u


def _fmt(v: float) -> float | int:
    if abs(v - round(v)) < 1e-9:
        return int(round(v))
    return round(v, 6)


def convert_units(value, from_unit: str, to_unit: str) -> dict:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return {"ok": False, "error": "value 必须是数字"}
    if not math.isfinite(num):
        return {"ok": False, "error": "value 必须是有限数字"}

    src_raw, dst_raw = str(from_unit or "").strip(), str(to_unit or "").strip()
    src, dst = _norm(src_raw), _norm(dst_raw)
    if not src or not dst:
        return {"ok": False, "error": "请同时提供 from_unit 和 to_unit"}
    if src not in _UNITS or dst not in _UNITS:
        return {"ok": False, "error": f"不支持从「{src_raw}」换算到「{dst_raw}」，或者两个单位不是同一类"}

    src_dim, src_unit = _UNITS[src]
    dst_dim, dst_unit = _UNITS[dst]
    if src_dim != dst_dim:
        return {"ok": False, "error": f"不支持从「{src_raw}」换算到「{dst_raw}」，或者两个单位不是同一类"}
    try:
        quantity = _UREG.Quantity(num, src_unit).to(dst_unit)
        out = float(quantity.magnitude)
    except pint.DimensionalityError:
        return {"ok": False, "error": f"不支持从「{src_raw}」换算到「{dst_raw}」，或者两个单位不是同一类"}
    except (pint.UndefinedUnitError, ValueError, OverflowError):
        return {"ok": False, "error": "这个单位换算不了，检查一下单位写法"}
    if not math.isfinite(out):
        return {"ok": False, "error": "换算结果不是有效数字"}
    return {"ok": True, "value": num, "from_unit": src_raw, "to_unit": dst_raw,
            "result": _fmt(out), "dimension": src_dim}
