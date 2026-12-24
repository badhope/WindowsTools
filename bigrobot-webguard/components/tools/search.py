"""LLM 工具 web_search：必应 RSS 联网搜索，返回标题/链接/摘要。"""
from __future__ import annotations

import json

from langbot_plugin.api.definition.components.tool.tool import Tool


class WebSearch(Tool):
    async def call(self, params, session, query_id):
        try:
            data = params if isinstance(params, dict) else {}
            query = str(data.get("query") or "").strip()
            if not query:
                return json.dumps({"ok": False, "error": "缺少 query 参数"}, ensure_ascii=False)
            return await self.plugin.run_search(query, data.get("limit"))
        except Exception as exc:  # noqa: BLE001
            return json.dumps(
                {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:200]},
                ensure_ascii=False,
            )
