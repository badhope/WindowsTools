"""实时天气查询：Open-Meteo（免 Key），中文城市名自动地理编码。"""
from __future__ import annotations

import math
import os
from datetime import date

import httpx

_GEO_URL = "https://geocoding-api.open-meteo.com/v1/search"
_FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
_WEEKDAYS = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")

_WMO = {
    0: "晴", 1: "大部晴朗", 2: "多云", 3: "阴", 45: "雾", 48: "雾凇",
    51: "小毛毛雨", 53: "毛毛雨", 55: "大毛毛雨", 56: "冻毛毛雨", 57: "强冻毛毛雨",
    61: "小雨", 63: "中雨", 65: "大雨", 66: "冻雨", 67: "强冻雨",
    71: "小雪", 73: "中雪", 75: "大雪", 77: "雪粒",
    80: "小阵雨", 81: "阵雨", 82: "强阵雨", 85: "阵雪", 86: "强阵雪",
    95: "雷阵雨", 96: "雷阵雨伴冰雹", 99: "强雷阵雨伴冰雹",
}


def weather_label(code) -> str:
    try:
        return _WMO.get(int(code), f"天气代码 {code}")
    except (TypeError, ValueError):
        return "未知天气"


def _verify_option():
    for path in (os.environ.get("SSL_CERT_FILE"), "/etc/ssl/certs/ca-certificates.crt",
                 "/etc/pki/tls/certs/ca-bundle.crt", "/etc/ssl/cert.pem"):
        if path and os.path.isfile(path):
            return path
    return True


def _weekday(date_str: str) -> str:
    try:
        return _WEEKDAYS[date.fromisoformat(date_str).weekday()]
    except Exception:
        return ""


async def _geocode(client: httpx.AsyncClient, city: str) -> dict | None:
    candidates = [city]
    if not city.endswith(("市", "县", "区", "盟", "旗")):
        candidates.append(city + "市")
    for name in candidates:
        try:
            resp = await client.get(_GEO_URL, params={"name": name, "count": 1, "language": "zh", "format": "json"})
            if resp.status_code >= 400:
                continue
            results = (resp.json() or {}).get("results") or []
            if results:
                return results[0]
        except Exception:
            continue
    return None


async def fetch_weather(city: str, days: int = 1, timeout_s: float = 12.0, transport=None) -> dict:
    name = (city or "").strip()
    if not name:
        return {"ok": False, "error": "缺城市名，比如 潮州、广州、北京"}
    try:
        n_days = max(1, min(3, int(days)))
    except (TypeError, ValueError):
        n_days = 1
    timeout = httpx.Timeout(max(3.0, min(float(timeout_s or 12.0), 30.0)))
    try:
        async with httpx.AsyncClient(timeout=timeout, verify=_verify_option(), follow_redirects=True, transport=transport) as client:
            place = await _geocode(client, name)
            if not place:
                return {"ok": False, "error": f"没找到「{name}」这个城市，换个更完整的名字试试（比如 潮州市）"}
            lat, lon = place.get("latitude"), place.get("longitude")
            if lat is None or lon is None:
                return {"ok": False, "error": "城市定位失败"}
            resp = await client.get(_FORECAST_URL, params={
                "latitude": lat, "longitude": lon,
                "current": "temperature_2m,relative_humidity_2m,apparent_temperature,precipitation,weather_code,wind_speed_10m",
                "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max",
                "timezone": "auto", "forecast_days": n_days,
            })
            if resp.status_code >= 400:
                return {"ok": False, "error": f"天气服务返回 HTTP {resp.status_code}"}
            data = resp.json() or {}
    except httpx.TimeoutException:
        return {"ok": False, "error": "天气查询超时"}
    except httpx.HTTPError:
        return {"ok": False, "error": "天气服务连接失败"}
    except Exception:
        return {"ok": False, "error": "天气查询出错"}

    cur = data.get("current") or {}
    daily = data.get("daily") or {}
    dates = daily.get("time") or []
    codes = daily.get("weather_code") or []
    highs = daily.get("temperature_2m_max") or []
    lows = daily.get("temperature_2m_min") or []
    rains = daily.get("precipitation_probability_max") or []
    out_days = []
    for i, d in enumerate(dates[:n_days]):
        out_days.append({
            "date": d,
            "weekday": _weekday(d),
            "weather": weather_label(codes[i] if i < len(codes) else None),
            "max_c": highs[i] if i < len(highs) else None,
            "min_c": lows[i] if i < len(lows) else None,
            "precip_prob": rains[i] if i < len(rains) else None,
        })
    return {
        "ok": True,
        "city": place.get("name") or name,
        "region": " ".join(x for x in (place.get("admin1"), place.get("country")) if x),
        "timezone": data.get("timezone") or "",
        "current": {
            "time": cur.get("time") or "",
            "weather": weather_label(cur.get("weather_code")),
            "temperature_c": cur.get("temperature_2m"),
            "feels_like_c": cur.get("apparent_temperature"),
            "humidity": cur.get("relative_humidity_2m"),
            "wind_kmh": cur.get("wind_speed_10m"),
            "precipitation_mm": cur.get("precipitation"),
        },
        "daily": out_days,
        "source": "Open-Meteo",
    }
