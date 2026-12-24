"""执行器：把清洗过的动作参数送到 LangBot 平台 API。

纯逻辑与 LangBot 运行时解耦：构造时注入 `call_platform_api` / `send_message` 两个协程，
测试里传假的即可。
"""
from __future__ import annotations

from datetime import datetime
from typing import Awaitable, Callable, Optional

from .redact import to_jsonable
from .registry import KIND_LOCAL, KIND_RAW, KIND_SEND, ActionSpec


class ActionExecutionError(RuntimeError):
    pass


CallPlatformApi = Callable[[str, str, dict], Awaitable[object]]
SendMessage = Callable[[str, str, str, object], Awaitable[object]]


class PlatformExecutor:
    def __init__(self, call_platform_api: CallPlatformApi, send_message: Optional[SendMessage] = None):
        self._call = call_platform_api
        self._send = send_message

    async def __call__(self, spec: ActionSpec, params: dict, bot_uuid: str):
        if spec.kind == KIND_LOCAL:
            if spec.name == "now":
                now = datetime.now().astimezone()
                return {
                    "iso": now.isoformat(timespec="seconds"),
                    "local": now.strftime("%Y-%m-%d %H:%M:%S %A"),
                    "weekday": now.isoweekday(),
                }
            raise ActionExecutionError(f"未知的本地动作：{spec.name}")

        if not bot_uuid:
            raise ActionExecutionError("缺少 bot_uuid，无法定位要调用的机器人")

        if spec.kind == KIND_SEND:
            if self._send is None:
                raise ActionExecutionError("宿主未提供 send_message")
            from langbot_plugin.api.entities.builtin.platform.message import MessageChain, Plain

            target_type = str(params.get("target_type") or "")
            if target_type not in ("group", "person"):
                raise ActionExecutionError("target_type 只能是 group 或 person")
            target_id = str(params.get("target_id") or "")
            if not target_id:
                raise ActionExecutionError("target_id 不能为空")
            chain = MessageChain([Plain(text=str(params.get("message") or ""))])
            result = await self._send(bot_uuid, target_type, target_id, chain)
            return to_jsonable(result)

        if spec.kind == KIND_RAW:
            # aiocqhttp 适配器的 call_platform_api 只认白名单里的 OneBot 动作
            result = await self._call(
                bot_uuid, "call_platform_api", {"action": spec.api, "params": dict(params)}
            )
            return to_jsonable(result)

        result = await self._call(bot_uuid, spec.api, dict(params))
        return to_jsonable(result)