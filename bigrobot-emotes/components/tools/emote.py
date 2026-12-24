"""LLM 工具 bigrobot_search_emote：检索机器人收藏的梗图库，命中后模型用 [表情包:关键词] 真发图。"""
from __future__ import annotations

import json

from langbot_plugin.api.definition.components.tool.tool import Tool


class SearchEmote(Tool):
    async def call(self, params, session, query_id):
        try:
            data = params if isinstance(params, dict) else {}
            keyword = str(data.get("keyword") or "").strip()
            return await self.plugin.run_emote_search(keyword)
        except Exception as exc:  # noqa: BLE001
            return json.dumps(
                {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:200]},
                ensure_ascii=False,
            )