import asyncio
import json

import httpx

from bigrobot_tools_core.calc import calculate
from bigrobot_tools_core.timeutil import current_time
from bigrobot_tools_core.units import convert_units
from bigrobot_tools_core.weather import fetch_weather, weather_label


def test_calculate_basic_and_safe():
    assert calculate("(1200*0.85+99)/3")["result"] == 373.0
    assert calculate("sqrt(144)+2^10")["result"] == 1036.0
    assert calculate("2**10")["result"] == 1024
    assert not calculate("__import__('os').system('id')")["ok"]
    assert not calculate("1/0")["ok"]
    assert not calculate("10**2000")["ok"]
    assert not calculate("(-1)**0.5")["ok"]


def test_convert_units():
    r = convert_units(5, "公里", "英里")
    assert r["ok"] and abs(r["result"] - 3.106856) < 1e-4
    assert convert_units(1, "斤", "g")["result"] == 500
    assert convert_units(100, "c", "f")["result"] == 212
    assert convert_units(1, "gb", "mb")["result"] == 1024
    assert not convert_units(1, "kg", "km")["ok"]
    assert not convert_units("nan", "m", "cm")["ok"]
    assert convert_units(1, "亩", "m2")["result"] == 666.666667


def test_time():
    r = current_time("Asia/Shanghai")
    assert r["ok"] and len(r["date"]) == 10 and r["weekday"].startswith("周")
    assert not current_time("No/Such_Zone")["ok"]


def test_weather_mock_fallback_city_suffix():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        if "geocoding-api" in str(request.url):
            if request.url.params.get("name") == "潮州市":
                return httpx.Response(200, json={"results": [{
                    "name": "潮州市", "latitude": 23.65, "longitude": 116.62,
                    "admin1": "广东省", "country": "中国",
                }]})
            return httpx.Response(200, json={"results": []})
        return httpx.Response(200, json={
            "timezone": "Asia/Shanghai",
            "current": {"time": "2026-12-25T03:30", "temperature_2m": 17.6,
                        "apparent_temperature": 15.7, "relative_humidity_2m": 74,
                        "wind_speed_10m": 18.6, "precipitation": 0.0, "weather_code": 3},
            "daily": {"time": ["2026-12-25"], "weather_code": [3],
                      "temperature_2m_max": [19.0], "temperature_2m_min": [12.0],
                      "precipitation_probability_max": [31]},
        })

    res = asyncio.run(fetch_weather("潮州", days=1, transport=httpx.MockTransport(handler)))
    assert res["ok"], res
    assert res["city"] == "潮州市" and res["current"]["weather"] == "阴"
    assert res["daily"][0]["weekday"] == "周五"
    assert any("name=%E6%BD%AE%E5%B7%9E%E5%B8%82" in u.lower() or "name=%e6%bd%ae%e5%b7%9e%e5%b8%82" in u.lower() for u in seen)


def test_weather_label():
    assert weather_label(0) == "晴"
    assert weather_label(95) == "雷阵雨"
    assert "天气代码" in weather_label(999)
