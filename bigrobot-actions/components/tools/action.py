"""LLM 工具 bigrobot_action：让模型按「风险分级」调用 LangBot 平台 API。

- L0 只读动作：Agent 可直接拿到结果；
- L1 可逆写：只有在部署档位 / 白名单 / 被授权 QQ 允许时才执行，否则拒绝；
- L2 破坏性：永远返回 pending_approval，由管理员用 /actions approve 才会执行。
"""
from __future__ import annotations

import json

from langbot_plugin.api.definition.components.tool.tool import Tool


class BigRobotAction(Tool):
    async def call(self, params, session, query_id):
        try:
            data = params if isinstance(params, dict) else {}
            action = str(data.get("action") or "").strip()
            if not action:
                return json.dumps({"status": "error", "error": "缺少 action 参数"}, ensure_ascii=False)
            raw_params = data.get("params")
            if raw_params is None:
                raw_params = {}
            return await self.plugin.run_tool(action, raw_params, session, raw_params=True)
        except Exception as exc:  # noqa: BLE001 —— 工具永远返回 JSON，不把异常抛给对话管线
            return json.dumps(
                {"status": "error", "error": f"{type(exc).__name__}: {exc}"[:200]},
                ensure_ascii=False,
            )