"""LLM 工具 calculate：安全算数。"""
from __future__ import annotations

import json

from langbot_plugin.api.definition.components.tool.tool import Tool


class Calculate(Tool):
    async def call(self, params, session, query_id):
        try:
            data = params if isinstance(params, dict) else {}
            expr = str(data.get("expression") or "").strip()
            if not expr:
                return json.dumps({"ok": False, "error": "缺少 expression 参数"}, ensure_ascii=False)
            return await self.plugin.run_calc(expr)
        except Exception as exc:  # noqa: BLE001
            return json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"[:200]}, ensure_ascii=False)
