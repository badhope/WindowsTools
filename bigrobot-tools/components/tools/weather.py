"""LLM 工具 get_weather：查城市实时天气和未来几天预报。"""
from __future__ import annotations

import json

from langbot_plugin.api.definition.components.tool.tool import Tool


class GetWeather(Tool):
    async def call(self, params, session, query_id):
        try:
            data = params if isinstance(params, dict) else {}
            city = str(data.get("city") or "").strip()
            if not city:
                return json.dumps({"ok": False, "error": "缺少 city 参数"}, ensure_ascii=False)
            return await self.plugin.run_weather(city, data.get("days", 1))
        except Exception as exc:  # noqa: BLE001
            return json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"[:200]}, ensure_ascii=False)
