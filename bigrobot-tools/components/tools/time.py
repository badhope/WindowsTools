"""LLM 工具 get_time：查当前日期、时间、星期。"""
from __future__ import annotations

import json

from langbot_plugin.api.definition.components.tool.tool import Tool


class GetTime(Tool):
    async def call(self, params, session, query_id):
        try:
            data = params if isinstance(params, dict) else {}
            return await self.plugin.run_time(str(data.get("timezone") or ""))
        except Exception as exc:  # noqa: BLE001
            return json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"[:200]}, ensure_ascii=False)
