"""LLM 工具 safe_fetch_url：SSRF 安全地抓取公网网页并返回正文文本。"""
from __future__ import annotations

import json

from langbot_plugin.api.definition.components.tool.tool import Tool


class SafeFetchUrl(Tool):
    async def call(self, params, session, query_id):
        try:
            data = params if isinstance(params, dict) else {}
            url = str(data.get("url") or "").strip()
            if not url:
                return json.dumps({"ok": False, "error": "缺少 url 参数"}, ensure_ascii=False)
            return await self.plugin.run_fetch(url, data.get("max_chars"))
        except Exception as exc:  # noqa: BLE001
            return json.dumps(
                {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:200]},
                ensure_ascii=False,
            )