"""LLM 工具 fetch_group_history：按需拉当前群最近最多 100 条群聊消息。"""
from __future__ import annotations

import json

from langbot_plugin.api.definition.components.tool.tool import Tool

from main import _session_identity


class FetchGroupHistory(Tool):
    async def call(self, params, session, query_id):
        try:
            data = params if isinstance(params, dict) else {}
            count = data.get("count")
            group_id, _, is_group = _session_identity(session)
            if not is_group or not group_id:
                return json.dumps(
                    {"ok": False, "error": "只能在群聊里拉取群聊记录"},
                    ensure_ascii=False,
                )
            return await self.plugin.fetch_group_history_tool(group_id, count)
        except Exception as exc:  # noqa: BLE001
            return json.dumps(
                {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:200]},
                ensure_ascii=False,
            )