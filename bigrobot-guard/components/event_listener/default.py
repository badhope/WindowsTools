"""EventListener：把 BigRobot 的三道护栏接到 LangBot 的消息生命周期上。

- GroupMessageReceived / PersonMessageReceived → 乒乓循环护栏（命中即丢弃，不进管线）
- GroupNormalMessageReceived / PersonNormalMessageReceived → 输入侧注入护栏（直接回绝，不进 LLM）
- NormalMessageResponded → 输出泄露护栏（改写回复）+ 拟人延迟/频控（超频丢弃）
                         + 记录我们发出的消息（循环护栏的「在回我们」判据）
"""
from __future__ import annotations

import asyncio
import logging

from langbot_plugin.api.definition.components.common.event_listener import EventListener
from langbot_plugin.api.entities import events, context
from langbot_plugin.api.entities.builtin.platform import message as platform_message

from bigrobot_guard_core.guardrail import detect_injection, detect_output
from bigrobot_guard_core.loop_guard import containment
from bigrobot_guard_core.throttle import send_delay

logger = logging.getLogger(__name__)

CHANNEL = "langbot"


def _ctype(comp) -> str:
    """兼容不同 SDK 版本：优先 type 字段，取不到再退回类名。"""
    t = getattr(comp, "type", None)
    if isinstance(t, str) and t:
        return t
    return comp.__class__.__name__


def _chain_text(chain) -> str:
    """只取 Plain 文本（Quote/At/Source 等不算正文）。"""
    parts: list[str] = []
    try:
        for comp in chain or []:
            if _ctype(comp) == "Plain":
                parts.append(str(getattr(comp, "text", "") or ""))
    except Exception:
        return ""
    return "".join(parts).strip()


def _find_quote(chain):
    try:
        for comp in chain or []:
            if _ctype(comp) == "Quote":
                return comp
    except Exception:
        return None
    return None


def _is_reply_to_us(plugin, chain, chat_key: str) -> bool:
    """这条群消息是不是在引用我们发的消息。

    LangBot 的 aiocqhttp 适配器会给 Quote 填 origin 原文（通过 get_msg），
    但插件的 record_outgoing 拿不到自己发出消息的 message_id，所以：
    1) 若 Quote.id 在我们记录过的 own ids 里 → 是；
    2) 否则拿 Quote.origin 的正文和上一句回复比对（相同或 bigram 包含率 ≥0.5）。
    """
    quote = _find_quote(chain)
    if quote is None:
        return False
    qid = getattr(quote, "id", None)
    if qid is not None and plugin.loop_guard.is_own_id(chat_key, str(qid)):
        return True
    last = plugin.loop_guard.last_reply(chat_key)
    qtext = _chain_text(getattr(quote, "origin", None))
    if qtext and last:
        if qtext.strip() == last.strip():
            return True
        if containment(qtext, last) >= 0.5:
            return True
    return False


class DefaultEventListener(EventListener):
    def __init__(self):
        super().__init__()

    async def initialize(self):
        await super().initialize()

        @self.handler(events.GroupMessageReceived)
        async def on_group_message(event_context: context.EventContext):
            try:
                await self._loop_guard(event_context, is_group=True)
            except Exception:
                logger.exception("bigrobot-guard: loop guard failed")

        @self.handler(events.PersonMessageReceived)
        async def on_person_message(event_context: context.EventContext):
            try:
                await self._loop_guard(event_context, is_group=False)
            except Exception:
                logger.exception("bigrobot-guard: loop guard failed (person)")

        @self.handler(events.GroupNormalMessageReceived)
        async def on_group_normal_message(event_context: context.EventContext):
            try:
                await self._injection_guard(event_context)
            except Exception:
                logger.exception("bigrobot-guard: injection guard failed")

        @self.handler(events.PersonNormalMessageReceived)
        async def on_person_normal_message(event_context: context.EventContext):
            try:
                await self._injection_guard(event_context)
            except Exception:
                logger.exception("bigrobot-guard: injection guard failed (person)")

        @self.handler(events.NormalMessageResponded)
        async def on_normal_message_responded(event_context: context.EventContext):
            try:
                await self._on_responded(event_context)
            except Exception:
                logger.exception("bigrobot-guard: responded hook failed")

    # ------------------------------------------------------------------ 1) 循环护栏

    async def _loop_guard(self, event_context: context.EventContext, *, is_group: bool):
        plugin = self.plugin
        await plugin.ensure_ready()
        if not plugin.loop_guard_enabled:
            return

        ev = event_context.event
        sender_id = str(getattr(ev, "sender_id", "") or "")
        if sender_id in plugin.owner_ids:
            return  # 主人不进本护栏

        chat_id = str(getattr(ev, "launcher_id", "") or "")
        chain = getattr(ev, "message_chain", None)
        text = _chain_text(chain)
        name = ""
        try:
            name = getattr(ev.message_event.sender, "member_name", "") or ""
        except Exception:
            pass

        chat_key = f"{CHANNEL}:{chat_id}"
        reply_self = _is_reply_to_us(plugin, chain, chat_key) if is_group else False
        verdict = plugin.loop_guard.inspect(
            channel=CHANNEL,
            chat_id=chat_id,
            peer_id=sender_id,
            text=text,
            name=name,
            is_group=is_group,
            reply_self=reply_self,
        )
        if not verdict.muted:
            return

        plugin.stats["loop_muted"] = plugin.stats.get("loop_muted", 0) + 1
        event_context.prevent_default()
        event_context.prevent_postorder()
        await plugin.persist()
        logger.info(
            "bigrobot-guard: loop guard muted peer %s in %s (%s)",
            sender_id,
            chat_id,
            verdict.reason,
        )

    # ------------------------------------------------------------------ 2) 注入护栏（输入侧）

    async def _injection_guard(self, event_context: context.EventContext):
        plugin = self.plugin
        await plugin.ensure_ready()
        if not plugin.injection_guard_enabled:
            return

        ev = event_context.event
        text = str(getattr(ev, "text_message", "") or "")
        if not text:
            text = _chain_text(getattr(ev, "message_chain", None))
        hit = detect_injection(text, plugin.extra_injection_patterns)
        if not hit:
            return

        plugin.stats["injection_blocked"] = plugin.stats.get("injection_blocked", 0) + 1
        await event_context.reply(
            platform_message.MessageChain(
                [platform_message.Plain(text=plugin.injection_reply)]
            )
        )
        event_context.prevent_default()
        event_context.prevent_postorder()
        logger.info("bigrobot-guard: injection blocked: %r", hit[:80])

    # ------------------------------------------------------------------ 3) 输出护栏 + 拟人节流

    async def _on_responded(self, event_context: context.EventContext):
        plugin = self.plugin
        await plugin.ensure_ready()

        ev = event_context.event
        text = str(getattr(ev, "response_text", "") or "")
        launcher_type = str(getattr(ev, "launcher_type", "") or "").lower()
        is_group = launcher_type == "group"
        chat_id = str(getattr(ev, "launcher_id", "") or "")

        # 3.1 输出侧：拦住 system prompt / 密钥泄露，整条替换成安全话术
        if plugin.output_guard_enabled and text:
            hit = detect_output(text, plugin.extra_output_patterns)
            if hit:
                safe = plugin.output_guard_reply or "这个话题先聊到这吧。"
                try:
                    ev.response_text = safe
                    ev.reply_message_chain = platform_message.MessageChain(
                        [platform_message.Plain(text=safe)]
                    )
                except Exception:
                    logger.exception("bigrobot-guard: failed to replace leaked reply")
                plugin.stats["output_blocked"] = plugin.stats.get("output_blocked", 0) + 1
                text = safe
                logger.info("bigrobot-guard: output guard hit: %r", hit[:80])

        # 3.2 拟人节流：群聊最小间隔 + 每小时上限 + 打字延迟
        if plugin.humanize_enabled and text:
            if is_group:
                wait = plugin.throttle.wait_seconds(chat_id)
                if wait < 0:
                    plugin.stats["hourly_cap_dropped"] = (
                        plugin.stats.get("hourly_cap_dropped", 0) + 1
                    )
                    event_context.prevent_default()
                    await plugin.persist()
                    logger.warning(
                        "bigrobot-guard: group %s reached hourly cap (%s/h), reply dropped",
                        chat_id,
                        plugin.throttle.cap,
                    )
                    return
                if wait > 0:
                    await asyncio.sleep(wait)
            delay = send_delay(
                len(text),
                is_group,
                plugin.rng,
                typing_cps=plugin.typing_cps,
                delay_cap=plugin.delay_cap,
            )
            if delay > 0:
                await asyncio.sleep(delay)
            if is_group:
                plugin.throttle.record(chat_id)

        # 3.3 记录我们发出的消息（给循环护栏的「在回我们 / 回声 / 秒回」用）
        if plugin.loop_guard_enabled and text:
            plugin.loop_guard.record_outgoing(f"{CHANNEL}:{chat_id}", None, text)
        await plugin.persist()