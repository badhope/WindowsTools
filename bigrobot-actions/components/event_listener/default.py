"""EventListener：借第一条群消息的 run scope，触发一次群名片自动同步。"""
from __future__ import annotations

import logging

from langbot_plugin.api.definition.components.common.event_listener import EventListener
from langbot_plugin.api.entities import context, events

logger = logging.getLogger(__name__)


class DefaultEventListener(EventListener):
    def __init__(self):
        super().__init__()

    async def initialize(self):
        await super().initialize()

        @self.handler(events.GroupMessageReceived)
        async def on_group_message(event_context: context.EventContext):
            try:
                await self.plugin.maybe_auto_sync_group_cards()
            except Exception:
                logger.exception("bigrobot-actions: group card trigger failed")

        @self.handler(events.PromptPreProcessing)
        async def on_prompt_preprocessing(event_context: context.EventContext):
            try:
                await self.plugin.maybe_auto_sync_group_cards()
            except Exception:
                logger.exception("bigrobot-actions: prompt card trigger failed")
