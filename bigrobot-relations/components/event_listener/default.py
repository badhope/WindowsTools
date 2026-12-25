"""EventListener：认人 + 最近群聊背景 + 用户消息尾部注入动态上下文。

- GroupMessageReceived：记录群聊最近短背景（只留最近 12 条截断摘要，供接话参考）；
- GroupNormalMessageReceived / PersonNormalMessageReceived：记录发送者昵称/群名/当前说话人，
  并把「群友印象 + 最近群聊」追加到当前用户消息尾部（带群友称呼前缀），
  不改 system 提示，确保静态人设前缀逐字节稳定、prompt cache 可以连续命中。
"""
from __future__ import annotations

import logging

from langbot_plugin.api.definition.components.common.event_listener import EventListener
from langbot_plugin.api.entities import context, events
from langbot_plugin.api.entities.builtin.provider import message as provider_message

logger = logging.getLogger(__name__)


def _id(value) -> str:
    v = getattr(value, "value", value)
    return str(v or "").strip()


def _chain_kind(comp) -> str:
    t = getattr(comp, "type", None)
    return str(t or comp.__class__.__name__)


def _chain_plain(chain) -> str:
    parts: list[str] = []
    for comp in chain or []:
        if _chain_kind(comp) in ("Plain", "text"):
            parts.append(str(getattr(comp, "text", "") or ""))
    return "".join(parts)


def _extract_background(chain) -> tuple[str, str]:
    """把消息链压成背景摘要：纯文本 > [图片] > [表情]。"""
    text = _chain_plain(chain).strip()
    if text:
        return text[:120], "text"
    kinds = {_chain_kind(comp) for comp in chain or []}
    if kinds & {"Image", "image"}:
        return "[图片]", "image"
    if kinds & {"Face", "face"}:
        return "[表情]", "face"
    return "", "other"


def _has_self_at(chain, bot_ids: set[str]) -> bool:
    for comp in chain or []:
        if _chain_kind(comp) in ("At", "at"):
            target = str(getattr(comp, "target", "") or getattr(comp, "qq", "") or "").strip()
            if target in bot_ids:
                return True
    return False


def _current_user_elements(ev) -> list:
    ce = provider_message.ContentElement
    raw = getattr(ev, "user_message_alter", None)
    if isinstance(raw, list):
        return list(raw)
    if isinstance(raw, str):
        return [ce.from_text(raw)]
    if raw is not None:
        return [ce.from_text(str(raw))]
    qmsg = getattr(getattr(ev, "query", None), "user_message", None)
    content = getattr(qmsg, "content", None)
    if isinstance(content, list):
        return list(content)
    if isinstance(content, str):
        return [ce.from_text(content)]
    txt = str(getattr(ev, "text_message", "") or "")
    return [ce.from_text(txt)] if txt else []


def _append_context(ev, *, speaker: str = "", block: str = "") -> bool:
    """把称呼前缀与动态上下文放到当前用户消息尾部，保留已有图文内容。"""
    ce = provider_message.ContentElement
    elements = _current_user_elements(ev)
    changed = False
    if speaker:
        tag = f"[群友·{speaker}] "
        idx = next((i for i, el in enumerate(elements) if getattr(el, "type", "") == "text"), None)
        if idx is None:
            elements.insert(0, ce.from_text(tag.strip()))
            changed = True
        else:
            cur = str(getattr(elements[idx], "text", "") or "")
            if not cur.startswith("[群友·"):
                elements[idx] = ce.from_text(tag + cur)
                changed = True
    if block:
        joined = "\n".join(
            str(getattr(el, "text", "") or "")
            for el in elements
            if getattr(el, "type", "") == "text"
        )
        marker = block.splitlines()[0] if block else ""
        if marker and marker not in joined:
            elements.append(ce.from_text("\n\n" + block))
            changed = True
    if changed:
        ev.user_message_alter = elements
    return changed


class DefaultEventListener(EventListener):
    def __init__(self):
        super().__init__()

    async def initialize(self):
        await super().initialize()

        @self.handler(events.GroupMessageReceived)
        async def on_group_message_received(event_context: context.EventContext):
            try:
                await self._on_group_ambient(event_context)
            except Exception:
                logger.exception("bigrobot-relations: record ambient group message failed")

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

    # ------------------------------------------------------------------ ambient context

    async def _on_group_ambient(self, event_context: context.EventContext):
        plugin = self.plugin
        await plugin.ensure_ready()
        if not plugin.recent_context_enabled:
            return
        ev = event_context.event
        gid = _id(getattr(ev, "launcher_id", ""))
        uid = _id(getattr(ev, "sender_id", ""))
        if not gid or not uid or uid in plugin.bot_ids:
            return
        chain = getattr(ev, "message_chain", None)
        if _has_self_at(chain, plugin.bot_ids):
            return  # 当前触发消息直接进管线，不重复记进背景
        text, kind = _extract_background(chain)
        if not text:
            return
        plain = _chain_plain(chain).strip()
        if plain.startswith("/") or plain.lower().startswith("ai"):
            return  # 命令或 ai 前缀触发不记入背景
        msg_event = getattr(ev, "message_event", None)
        sender = getattr(msg_event, "sender", None)
        name = (
            str(getattr(sender, "member_name", "") or "")
            or str(getattr(sender, "nickname", "") or "")
            or f"群友{uid[-4:]}"
        )
        if plugin.record_recent_group(gid, uid, name, text, kind=kind):
            plugin.schedule_persist()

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
        skey = f"group_{gid}"
        if plugin.inject_enabled:
            try:
                block = plugin.build_user_context(skey)
                if block:
                    _append_context(ev, speaker=name, block=block)
                    plugin.store.stats["injected"] = plugin.store.stats.get("injected", 0) + 1
            except Exception:
                logger.exception("bigrobot-relations: attach context to user message failed")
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
        skey = f"person_{uid}"
        if plugin.inject_enabled:
            try:
                block = plugin.build_user_context(skey)
                if block:
                    _append_context(ev, block=block)
                    plugin.store.stats["injected"] = plugin.store.stats.get("injected", 0) + 1
            except Exception:
                logger.exception("bigrobot-relations: attach private context failed")
        plugin.schedule_persist()
