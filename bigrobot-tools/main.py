"""BigRobot Tools —— QQ 群聊机器人的日常工具箱。

给模型提供四个轻量工具：实时天气、当前时间、安全计算、单位换算。
不依赖付费 API Key，网络失败和异常都返回可读的 JSON，不向对话管线抛错。
"""
from __future__ import annotations

import json
import logging
import os
import sys

_PLUGIN_ROOT = os.path.dirname(os.path.abspath(__file__))
if _PLUGIN_ROOT not in sys.path:
    sys.path.insert(0, _PLUGIN_ROOT)

from langbot_plugin.api.definition.plugin import BasePlugin

from bigrobot_tools_core.calc import calculate
from bigrobot_tools_core.timeutil import current_time
from bigrobot_tools_core.units import convert_units
from bigrobot_tools_core.weather import fetch_weather

logger = logging.getLogger(__name__)


def _as_bool(value, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        s = value.strip().lower()
        if s in ("0", "false", "no", "off", ""):
            return False
        if s in ("1", "true", "yes", "on"):
            return True
    return default


def _as_float(value, default: float, lo: float, hi: float) -> float:
    try:
        n = float(value)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, n))


class BigRobotToolsPlugin(BasePlugin):
    def __init__(self):
        super().__init__()
        self.weather_enabled = True
        self.default_timezone = "Asia/Shanghai"
        self.timeout_s = 12.0

    async def initialize(self) -> None:
        self.sync_config()

    def sync_config(self) -> None:
        cfg = self.get_config() or {}
        self.weather_enabled = _as_bool(cfg.get("weather_enabled"), True)
        self.default_timezone = str(cfg.get("default_timezone") or "Asia/Shanghai").strip() or "Asia/Shanghai"
        self.timeout_s = _as_float(cfg.get("timeout_s"), 12.0, 3.0, 30.0)

    async def ensure_ready(self) -> None:
        self.sync_config()

    def _json(self, data: dict) -> str:
        return json.dumps(data, ensure_ascii=False, default=str)

    async def run_weather(self, city: str, days=1) -> str:
        await self.ensure_ready()
        if not self.weather_enabled:
            return self._json({"ok": False, "error": "天气查询已在插件配置中关闭"})
        return self._json(await fetch_weather(str(city or ""), days=days, timeout_s=self.timeout_s))

    async def run_time(self, timezone: str = "") -> str:
        await self.ensure_ready()
        tz = str(timezone or self.default_timezone)
        return self._json(current_time(tz))

    async def run_calc(self, expression: str) -> str:
        await self.ensure_ready()
        return self._json(calculate(str(expression or "")))

    async def run_convert(self, value, from_unit: str, to_unit: str) -> str:
        await self.ensure_ready()
        return self._json(convert_units(value, str(from_unit or ""), str(to_unit or "")))

    def status_text(self) -> str:
        return "\n".join([
            "日常工具箱（BigRobot Tools）状态",
            f"· 天气查询：{'开' if self.weather_enabled else '关'}（Open-Meteo，超时 {self.timeout_s:g}s）",
            f"· 默认时区：{self.default_timezone}",
            "· 工具：get_weather / get_time / calculate / convert_units",
        ])
