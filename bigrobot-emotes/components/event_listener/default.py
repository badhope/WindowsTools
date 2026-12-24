"""EventListener：把表情/梗图渲染、拟人分段、提示词提示接到 LangBot 生命周期上。

- PromptPreProcessing（Chat 管线）→ 给 system 提示追加「可用 [表情:名]/[表情包:关键词]」；
- NormalMessageResponded → 把回复文本翻成 Face/Image/Plain 消息链；长回复分段，
  首条走管线的 reply_message_chain，其余气泡由后台任务按间隔补发。
"""
from __future__ import annotations

import logging

from langbot_plugin.api.definition.components.common.event_listener import EventListener
from langbot_plugin.api.entities import events, context
from langbot_plugin.api.entities.builtin.platform import message as platform_message

logger = logging.getLogger(__name__)


class DefaultEventListener(EventListener):
    def __init__(self):
        super().__init__()

    async def initialize(self):
        await super().initialize()
        plugin = self.plugin

        @self.handler(events.PromptPreProcessing)
        async def on_prompt_preprocessing(event_context: context.EventContext):
            try:
                await self._on_prompt_preprocessing(event_context)
            except Exception:
                logger.exception("bigrobot-emotes: prompt hint hook failed")

        @self.handler(events.NormalMessageResponded)
        async def on_normal_message_responded(event_context: context.EventContext):
            try:
                await self._on_responded(event_context)
            except Exception:
                logger.exception("bigrobot-emotes: responded hook failed")

        logger.info("bigrobot-emotes: listeners registered (plugin=%s)", type(plugin).__name__)

    # ------------------------------------------------------------------ prompt hint

    async def _on_prompt_preprocessing(self, event_context: context.EventContext):
        plugin = self.plugin
        await plugin.ensure_ready()
        try:
            plugin.remember_query(event_context.event)
        except Exception:
            logger.exception("bigrobot-emotes: remember_query failed")
        if not plugin.render_enabled or not plugin.prompt_hint_enabled:
            return
        ev = event_context.event
        hint = plugin.preprocess_hint()
        try:
            messages = list(getattr(ev, "default_prompt", None) or [])
        except Exception:
            messages = []
        for msg in reversed(messages):
            if getattr(msg, "role", "") == "system" and isinstance(getattr(msg, "content", None), str):
                if "【表情与梗图】" in msg.content:
                    return  # 已经注入过，别每轮重复堆叠
                msg.content = msg.content + hint
                return
        # 没有可追加的 system 消息时放弃注入，不擅自改动对话历史
        logger.debug("bigrobot-emotes: no system message in default_prompt, hint skipped")

    # ------------------------------------------------------------------ reply rendering

    async def _on_responded(self, event_context: context.EventContext):
        plugin = self.plugin
        await plugin.ensure_ready()
        if not plugin.render_enabled:
            return
        ev = event_context.event
        text = str(getattr(ev, "response_text", "") or "")
        if not text.strip():
            return
        text = plugin.maybe_auto_laugh(ev, text)
        ev.response_text = text

        chains = plugin.build_reply(text)
        if not chains:
            # 整条回复只有认不出来的表情标记：给一个不泄露标记原文的兜底
            fallback = platform_message.MessageChain([platform_message.Plain(text="…")])
            ev.response_text = "…"
            ev.reply_message_chain = fallback
            return

        first, extras = chains[0], chains[1:]
        ev.response_text = str(first)
        ev.reply_message_chain = first
        plugin.record_sent(chains, text)
        if extras:
            plugin.spawn_extra_parts(event_context, extras)
        await plugin.persist()