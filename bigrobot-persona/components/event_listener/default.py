"""EventListener：把角色卡注入与人设质量闸门接到 LangBot 的消息生命周期上。

- GroupNormalMessageReceived / PersonNormalMessageReceived → 记住用户这一句原话
  （质量闸门里的「复述原话 / 危机先列步骤 / 讲笑话夹带事故」判定需要 query）；
- PromptPreProcessing → 把当前角色卡注入 Chat 管线的 system 提示词；
- NormalMessageResponded → 规则体检 + 角色守卫；按 gate_mode 决定只记录、重写一次或两版择优。
"""
from __future__ import annotations

import logging

from langbot_plugin.api.definition.components.common.event_listener import EventListener
from langbot_plugin.api.entities import events, context
from langbot_plugin.api.entities.builtin.platform import message as platform_message

from main import session_key
from bigrobot_persona_core import quality

logger = logging.getLogger(__name__)


def _ctype(comp) -> str:
    t = getattr(comp, "type", None)
    if isinstance(t, str) and t:
        return t
    return comp.__class__.__name__


def _chain_text(chain) -> str:
    parts: list[str] = []
    try:
        for comp in chain or []:
            if _ctype(comp) == "Plain":
                parts.append(str(getattr(comp, "text", "") or ""))
    except Exception:
        return ""
    return "".join(parts).strip()


class DefaultEventListener(EventListener):
    def __init__(self):
        super().__init__()

    async def initialize(self):
        await super().initialize()

        @self.handler(events.GroupNormalMessageReceived)
        async def on_group_normal(event_context: context.EventContext):
            try:
                await self._remember(event_context)
            except Exception:
                logger.exception("bigrobot-persona: remember user message failed (group)")
            try:
                await self._attach_images(event_context)
            except Exception:
                logger.exception("bigrobot-persona: attach images failed (group)")

        @self.handler(events.PersonNormalMessageReceived)
        async def on_person_normal(event_context: context.EventContext):
            try:
                await self._remember(event_context)
            except Exception:
                logger.exception("bigrobot-persona: remember user message failed (person)")
            try:
                await self._attach_images(event_context)
            except Exception:
                logger.exception("bigrobot-persona: attach images failed (person)")

        @self.handler(events.PromptPreProcessing)
        async def on_prompt_preprocessing(event_context: context.EventContext):
            try:
                await self._on_prompt_preprocessing(event_context)
            except Exception:
                logger.exception("bigrobot-persona: prompt injection hook failed")

        @self.handler(events.NormalMessageResponded)
        async def on_normal_message_responded(event_context: context.EventContext):
            try:
                await self._on_responded(event_context)
            except Exception:
                logger.exception("bigrobot-persona: quality gate hook failed")

    # ------------------------------------------------------------------ remember query

    async def _remember(self, event_context: context.EventContext):
        plugin = self.plugin
        await plugin.ensure_ready()
        ev = event_context.event
        text = str(getattr(ev, "text_message", "") or "").strip()
        if not text:
            text = _chain_text(getattr(ev, "message_chain", None))
        if not text:
            return
        plugin.remember_user_message(
            getattr(ev, "launcher_type", ""), getattr(ev, "launcher_id", ""), text
        )

    async def _attach_images(self, event_context: context.EventContext):
        plugin = self.plugin
        await plugin.ensure_ready()
        ev = event_context.event
        if plugin.attach_images_to_user_message(ev):
            await plugin.persist()

    # ------------------------------------------------------------------ persona injection

    async def _on_prompt_preprocessing(self, event_context: context.EventContext):
        plugin = self.plugin
        await plugin.ensure_ready()
        if not plugin.inject_enabled:
            return
        ev = event_context.event
        messages = getattr(ev, "default_prompt", None)
        if messages is None:
            return
        skey = str(getattr(ev, "session_name", "") or "").strip() or None
        try:
            changed = plugin.inject_into_messages(messages, skey)
        except Exception:
            logger.exception("bigrobot-persona: inject_into_messages failed")
            return
        if changed:
            plugin.stats["injected"] = plugin.stats.get("injected", 0) + 1
            plugin._touch()

    # ------------------------------------------------------------------ quality gate

    async def _on_responded(self, event_context: context.EventContext):
        plugin = self.plugin
        await plugin.ensure_ready()
        if plugin.gate_mode == "off":
            return
        ev = event_context.event
        text = str(getattr(ev, "response_text", "") or "")
        if not text.strip():
            text = _chain_text(getattr(ev, "reply_message_chain", None))
        if not text.strip():
            return
        launcher_type = getattr(ev, "launcher_type", "")
        skey = session_key(launcher_type, getattr(ev, "launcher_id", ""))
        channel = "qq_group" if str(getattr(launcher_type, "value", launcher_type)).lower() == "group" else "qq_private"
        query = plugin.last_user_text(skey)

        filter_leak = (
            bool(getattr(ev, "_filter_leak_detected", False))
            or quality.is_filter_leak_text(text)
            or text.strip() in ("这题被风控拦了，换个问法。", "刚信号抽了一下，你再说一遍？")
        )
        result = await plugin.gate_reply(text, query, skey, channel, filter_leak=filter_leak)
        if result.get("changed"):
            new_text = result["text"]
            try:
                ev.response_text = new_text
                ev.reply_message_chain = platform_message.MessageChain(
                    [platform_message.Plain(text=new_text)]
                )
            except Exception:
                logger.exception("bigrobot-persona: failed to replace gated reply")
        await plugin.persist()
