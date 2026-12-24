"""常用单位换算：长度、重量、面积、体积、速度、数据量、时间、温度。"""
from __future__ import annotations

_ALIASES = {
    "米": "m", "厘米": "cm", "毫米": "mm", "千米": "km", "公里": "km", "英寸": "inch",
    "英尺": "ft", "码": "yd", "英里": "mile", "斤": "斤", "两": "两", "公斤": "kg",
    "千克": "kg", "克": "g", "吨": "t", "磅": "lb", "盎司": "oz", "平方米": "m2",
    "平方公里": "km2", "亩": "亩", "公顷": "hectare", "升": "l", "毫升": "ml",
    "立方米": "m3", "节": "knot", "小时": "h", "分钟": "min", "秒": "s", "天": "day",
}
_TABLE = {
    "length": {
        "mm": 0.001, "cm": 0.01, "m": 1.0, "km": 1000.0, "inch": 0.0254,
        "ft": 0.3048, "yd": 0.9144, "mile": 1609.344, "里": 500.0, "尺": 1 / 3, "寸": 1 / 30,
    },
    "mass": {
        "mg": 1e-6, "g": 0.001, "kg": 1.0, "t": 1000.0, "斤": 0.5, "两": 0.05,
        "lb": 0.45359237, "oz": 0.028349523125,
    },
    "area": {
        "cm2": 1e-4, "m2": 1.0, "km2": 1e6, "亩": 2000 / 3, "hectare": 10000.0,
    },
    "volume": {"ml": 0.001, "l": 1.0, "m3": 1000.0, "gallon": 3.785411784},
    "speed": {"m/s": 1.0, "km/h": 1 / 3.6, "mph": 0.44704, "knot": 0.514444},
    "data": {"b": 1.0, "kb": 1024.0, "mb": 1024.0 ** 2, "gb": 1024.0 ** 3, "tb": 1024.0 ** 4},
    "time": {"ms": 0.001, "s": 1.0, "min": 60.0, "h": 3600.0, "day": 86400.0},
}
_TEMP_ALIASES = {"c": "c", "℃": "c", "摄氏度": "c", "f": "f", "℉": "f", "华氏度": "f", "k": "k", "开尔文": "k"}


def _norm(unit: str) -> str:
    u = str(unit or "").strip()
    low = u.lower()
    return _ALIASES.get(u) or _ALIASES.get(low) or low


def _fmt(v: float) -> float | int:
    if abs(v - round(v)) < 1e-10:
        return int(round(v))
    return round(v, 6)


def convert_units(value, from_unit: str, to_unit: str) -> dict:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return {"ok": False, "error": "value 必须是数字"}
    src_raw, dst_raw = str(from_unit or "").strip(), str(to_unit or "").strip()
    src, dst = _norm(src_raw), _norm(dst_raw)
    if not src or not dst:
        return {"ok": False, "error": "请同时提供 from_unit 和 to_unit"}
    sa, da = _TEMP_ALIASES.get(src), _TEMP_ALIASES.get(dst)
    if sa or da:
        if not (sa and da):
            return {"ok": False, "error": "温度单位要和温度单位换算（C/F/K）"}
        c = num if sa == "c" else (num - 32) * 5 / 9 if sa == "f" else num - 273.15
        out = c if da == "c" else c * 9 / 5 + 32 if da == "f" else c + 273.15
        return {"ok": True, "value": num, "from_unit": src_raw, "to_unit": dst_raw, "result": _fmt(out)}
    for dim, table in _TABLE.items():
        if src in table and dst in table:
            out = num * table[src] / table[dst]
            return {"ok": True, "value": num, "from_unit": src_raw, "to_unit": dst_raw, "result": _fmt(out), "dimension": dim}
    return {"ok": False, "error": f"不支持从「{src_raw}」换算到「{dst_raw}」，或者两个单位不是同一类"}
