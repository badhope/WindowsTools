"""LLM 工具 remember_peer：把当前说话人主动说出的长期偏好/外号记进印象卡。"""
from __future__ import annotations

import json

from langbot_plugin.api.definition.components.tool.tool import Tool

from main import _session_identity


class RememberPeer(Tool):
    async def call(self, params, session, query_id):
        try:
            data = params if isinstance(params, dict) else {}
            note = str(data.get("note") or "").strip()
            alias = str(data.get("alias") or "").strip()
            if not note and not alias:
                return json.dumps({"ok": False, "error": "note 和 alias 不能都为空"}, ensure_ascii=False)
            scope, uid, _ = _session_identity(session)
            if not uid:
                return json.dumps({"ok": False, "error": "拿不到当前说话人身份"}, ensure_ascii=False)
            return await self.plugin.remember_peer_tool(scope, uid, note, alias)
        except Exception as exc:  # noqa: BLE001
            return json.dumps(
                {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:200]},
                ensure_ascii=False,
            )