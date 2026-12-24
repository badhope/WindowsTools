"""LLM 工具 convert_units：常用单位换算。"""
from __future__ import annotations

import json

from langbot_plugin.api.definition.components.tool.tool import Tool


class ConvertUnits(Tool):
    async def call(self, params, session, query_id):
        try:
            data = params if isinstance(params, dict) else {}
            value = data.get("value")
            if value is None or value == "":
                return json.dumps({"ok": False, "error": "缺少 value 参数"}, ensure_ascii=False)
            return await self.plugin.run_convert(value, data.get("from_unit") or "", data.get("to_unit") or "")
        except Exception as exc:  # noqa: BLE001
            return json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"[:200]}, ensure_ascii=False)
