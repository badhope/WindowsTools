"""EventListener：自动认人 + PromptPreProcessing 注入群友印象。

- GroupNormalMessageReceived / PersonNormalMessageReceived：只记录发送者昵称、群名与
  「当前说话人」，不保存聊天正文；
- PromptPreProcessing：把当前说话人与同群熟人的印象压缩成一段内部参考，追加到 system。
"""
from __future__ import annotations

import logging

from langbot_plugin.api.definition.components.common.event_listener import EventListener
from langbot_plugin.api.entities import context, events

logger = logging.getLogger(__name__)


def _id(value) -> str:
    v = getattr(value, "value", value)
    return str(v or "").strip()


class DefaultEventListener(EventListener):
    def __init__(self):
        super().__init__()

    async def initialize(self):
        await super().initialize()

        @self.handler(events.GroupNormalMessageReceived)
        async def on_group_normal(event_context: context.EventContext):
            try:
                await self._on_group(event_context)
            except Exception:
                logger.exception("bigrobot-relations: record group member failed")

        @self.handler(events.PersonNormalMessageReceived)
        async def on_person_normal(event_context: context.EventContext):
            try:
                await self._on_person(event_context)
            except Exception:
                logger.exception("bigrobot-relations: record private peer failed")

        @self.handler(events.PromptPreProcessing)
        async def on_prompt_preprocessing(event_context: context.EventContext):
            try:
                await self._on_prompt(event_context)
            except Exception:
                logger.exception("bigrobot-relations: prompt injection hook failed")

    async def _on_group(self, event_context: context.EventContext):
        plugin = self.plugin
        await plugin.ensure_ready()
        ev = event_context.event
        msg_event = getattr(ev, "message_event", None)
        sender = getattr(msg_event, "sender", None)
        group = getattr(sender, "group", None)
        if group is None:
            group = getattr(msg_event, "group", None)

        gid = _id(getattr(group, "id", "")) or _id(getattr(ev, "launcher_id", ""))
        uid = _id(getattr(sender, "id", "")) or _id(getattr(ev, "sender_id", ""))
        if not gid or not uid:
            return
        name = (
            str(getattr(sender, "member_name", "") or "")
            or str(getattr(sender, "special_title", "") or "")
            or f"群友{uid[-4:]}"
        )
        group_name = str(getattr(group, "name", "") or "")
        title = str(getattr(sender, "special_title", "") or "")

        plugin.record_group_message(gid, uid, name, group_name=group_name)
        if title and plugin.auto_learn_names:
            m = plugin.store.get_member(gid, uid)
            if m is not None and m.get("title") != title:
                m["title"] = title[:12]
        plugin.schedule_persist()

    async def _on_person(self, event_context: context.EventContext):
        plugin = self.plugin
        await plugin.ensure_ready()
        ev = event_context.event
        msg_event = getattr(ev, "message_event", None)
        sender = getattr(msg_event, "sender", None)
        uid = _id(getattr(sender, "id", "")) or _id(getattr(ev, "launcher_id", ""))
        if not uid:
            return
        name = (
            str(getattr(sender, "nickname", "") or "")
            or str(getattr(sender, "remark", "") or "")
            or f"朋友{uid[-4:]}"
        )
        plugin.record_private_message(uid, name)
        plugin.schedule_persist()

    async def _on_prompt(self, event_context: context.EventContext):
        plugin = self.plugin
        await plugin.ensure_ready()
        if not plugin.inject_enabled:
            return
        ev = event_context.event
        messages = getattr(ev, "default_prompt", None)
        if messages is None:
            return
        skey = str(getattr(ev, "session_name", "") or "").strip()
        if not skey:
            return
        try:
            if plugin.inject_into_messages(messages, skey):
                plugin.schedule_persist()
        except Exception:
            logger.exception("bigrobot-relations: inject_into_messages failed")