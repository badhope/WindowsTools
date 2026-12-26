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

from bigrobot_guard_core.guardrail import detect_filter_leak, detect_hard_sensitive, detect_injection, detect_output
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


def _is_at_us(plugin, chain) -> bool:
    """消息里是否 @ 了我们自己的 QQ。"""
    self_qq = str(getattr(plugin, "self_qq_id", "") or "")
    if not self_qq:
        return False
    try:
        for comp in chain or []:
            if _ctype(comp) == "At" and str(getattr(comp, "target", "") or "") == self_qq:
                return True
    except Exception:
        return False
    return False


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
        chat_id = str(getattr(ev, "launcher_id", "") or "")
        chain = getattr(ev, "message_chain", None)
        text = _chain_text(chain)

        # 群聊里没 @ 我们、也没引用我们的斜杠命令，直接当普通群聊丢弃：
        # 不依赖 LangBot 的 command_settings，防止配置被重置后又把 /help 当命令接走。
        if is_group and text.lstrip().startswith(("/", "／")):
            chat_key = f"{CHANNEL}:{chat_id}"
            reply_self = _is_reply_to_us(plugin, chain, chat_key)
            mentioned_self = _is_at_us(plugin, chain)
            if not (reply_self or mentioned_self):
                plugin.stats["command_blocked"] = plugin.stats.get("command_blocked", 0) + 1
                event_context.prevent_default()
                event_context.prevent_postorder()
                logger.info(
                    "bigrobot-guard: blocked unmentioned group slash command from %s in %s",
                    sender_id,
                    chat_id,
                )
                return

        if sender_id in plugin.owner_ids:
            return  # 主人不进本护栏

        # 入口硬闸：本人 QQ 或已登记的机器人 QQ 发来的消息（含群聊/私聊）直接丢弃，不回复。
        if plugin.entry_guard_enabled and sender_id and (
            sender_id == plugin.self_qq_id or sender_id in plugin.bot_qq_ids
        ):
            plugin.stats["bot_blocked"] = plugin.stats.get("bot_blocked", 0) + 1
            event_context.prevent_default()
            event_context.prevent_postorder()
            logger.info(
                "bigrobot-guard: entry guard dropped bot message from %s in %s",
                sender_id,
                chat_id,
            )
            return

        name = ""
        try:
            name = getattr(ev.message_event.sender, "member_name", "") or ""
        except Exception:
            pass

        chat_key = f"{CHANNEL}:{chat_id}"
        reply_self = _is_reply_to_us(plugin, chain, chat_key) if is_group else False
        mentioned_self = _is_at_us(plugin, chain) if is_group else False
        trigger = bool(is_group and (reply_self or mentioned_self))
        if is_group and not trigger:
            # 没 @ 我们也没引用我们的普通群聊不进入对刷状态机；
            # 否则真人连发几条图片/单字/表情也会被判定成“极短连击”而禁言。
            return
        verdict = plugin.loop_guard.inspect(
            channel=CHANNEL,
            chat_id=chat_id,
            peer_id=sender_id,
            text=text,
            name=name,
            is_group=is_group,
            reply_self=reply_self,
            mentioned_self=mentioned_self,
            fast_reply_enabled=bool(plugin.entry_guard_enabled and plugin.fast_reply_guard_enabled),
            fast_reply_window_s=plugin.fast_reply_window_s,
        )
        if verdict.muted:
            plugin.stats["loop_muted"] = plugin.stats.get("loop_muted", 0) + 1
            if verdict.reason == "fast_reply_loop":
                plugin.stats["fast_reply_muted"] = plugin.stats.get("fast_reply_muted", 0) + 1
            event_context.prevent_default()
            event_context.prevent_postorder()
            await plugin.persist()
            logger.info(
                "bigrobot-guard: loop guard muted peer %s in %s (%s)",
                sender_id,
                chat_id,
                verdict.reason,
            )
            return

        # 群内触发闸门：只有 @ 我们或引用我们的触发型消息才参与。
        if trigger:
            # 群忙闸门：上一个触发还在生成/拟人延迟中时，其他触发直接丢弃，
            # 保证同一个群同时只有一条 LLM 请求在跑，避免多人连 @ 把管线堵死。
            if plugin.busy_guard_enabled and plugin.is_busy(True, chat_id):
                plugin.stats["busy_dropped"] = plugin.stats.get("busy_dropped", 0) + 1
                plugin.note_pending_mention(True, chat_id, name or sender_id)
                event_context.prevent_default()
                event_context.prevent_postorder()
                logger.info(
                    "bigrobot-guard: busy guard dropped trigger from %s in %s (reply in flight)",
                    sender_id,
                    chat_id,
                )
                return
            # 群内短时防刷：超出窗口配额的触发消息直接丢弃不进 LLM。
            if plugin.entry_guard_enabled and not plugin.entry_guard.allow_trigger(chat_id):
                plugin.stats["flood_dropped"] = plugin.stats.get("flood_dropped", 0) + 1
                event_context.prevent_default()
                event_context.prevent_postorder()
                logger.info(
                    "bigrobot-guard: flood guard dropped trigger from %s in %s (%s per %ss)",
                    sender_id,
                    chat_id,
                    plugin.entry_guard.max_triggers,
                    plugin.entry_guard.window_s,
                )
                return
            if plugin.busy_guard_enabled:
                plugin.begin_busy(True, chat_id, event_context)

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
        if hit:
            reply = plugin.injection_reply
            stat = "injection_blocked"
        elif plugin.sensitive_guard_enabled:
            hit = detect_hard_sensitive(text, plugin.extra_sensitive_patterns)
            reply = plugin.sensitive_reply
            stat = "sensitive_blocked"
        else:
            return
        if not hit:
            return

        plugin.stats[stat] = plugin.stats.get(stat, 0) + 1
        await event_context.reply(
            platform_message.MessageChain(
                [platform_message.Plain(text=reply)]
            )
        )
        event_context.prevent_default()
        event_context.prevent_postorder()
        # 输入被拦下时不会走到 NormalMessageResponded，这里释放群忙标记，避免群被白锁一轮。
        try:
            is_group = str(getattr(ev, "launcher_type", "") or "").lower() == "group"
            chat_id = str(getattr(ev, "launcher_id", "") or "")
            if is_group and chat_id:
                plugin.release_busy(True, chat_id, cooldown=0.0)
        except Exception:
            pass
        logger.info("bigrobot-guard: %s hit: %r", stat, hit[:80])

    # ------------------------------------------------------------------ 3) 输出护栏 + 拟人节流

    async def _on_responded(self, event_context: context.EventContext):
        plugin = self.plugin
        await plugin.ensure_ready()

        ev = event_context.event
        text = str(getattr(ev, "response_text", "") or "")
        launcher_type = str(getattr(ev, "launcher_type", "") or "").lower()
        is_group = launcher_type == "group"
        chat_id = str(getattr(ev, "launcher_id", "") or "")

        # 3.1 输出侧：拦住 system prompt / 密钥泄露 / 上游英文风控报错，整条替换成安全话术
        output_blocked = False
        if plugin.output_guard_enabled and text:
            hit = detect_output(text, plugin.extra_output_patterns)
            safe = plugin.output_guard_reply or "这个话题先聊到这吧。"
            if hit:
                output_blocked = True
            if not hit:
                hit = detect_filter_leak(text)
                if hit:
                    safe = plugin.filter_leak_reply or "刚信号抽了一下，你再说一遍？"
                    stat = "filter_leak_blocked"
            if hit:
                try:
                    ev.response_text = safe
                    ev.reply_message_chain = platform_message.MessageChain(
                        [platform_message.Plain(text=safe)]
                    )
                except Exception:
                    logger.exception("bigrobot-guard: failed to replace leaked reply")
                stat_name = "output_blocked" if output_blocked else "filter_leak_blocked"
                plugin.stats[stat_name] = plugin.stats.get(stat_name, 0) + 1
                text = safe
                if stat_name == "filter_leak_blocked":
                    try:
                        setattr(ev, "_filter_leak_detected", True)
                    except Exception:
                        pass
                logger.info("bigrobot-guard: %s hit: %r", stat_name, hit[:80])

        # 3.1b 群忙期间被挡下的其他 @：在当前正常回复末尾带一句口语挂单；
        # 风控/泄露兜底句不是正常回复，不把挂单拼在它后面（留着下次正常回复再说），
        # 避免出现“这题被风控拦了。后面点名的小明别急”这种出戏拼接。
        filter_leak_replaced = bool(getattr(ev, "_filter_leak_detected", False))
        if is_group and plugin.pending_notice_enabled and text and not filter_leak_replaced \
                and not output_blocked:
            names = plugin.take_pending_mentions(True, chat_id)
            notice = plugin.pending_notice_text(names)
            if notice:
                new_text = text + " " + notice
                try:
                    chain = getattr(ev, "reply_message_chain", None)
                    if chain is not None and isinstance(getattr(chain, "root", None), list):
                        chain.root.append(platform_message.Plain(text=" " + notice))
                    else:
                        ev.reply_message_chain = platform_message.MessageChain(
                            [platform_message.Plain(text=new_text)]
                        )
                    ev.response_text = new_text
                except Exception:
                    logger.exception("bigrobot-guard: failed to append pending mention notice")
                text = new_text

        # 3.2 拟人节流：群聊最小间隔 + 每小时上限 + 打字延迟
        if plugin.humanize_enabled and text:
            if is_group:
                wait = plugin.throttle.wait_seconds(chat_id)
                if wait < 0:
                    plugin.stats["hourly_cap_dropped"] = (
                        plugin.stats.get("hourly_cap_dropped", 0) + 1
                    )
                    event_context.prevent_default()
                    plugin.take_pending_mentions(is_group, chat_id)
                    plugin.release_busy(is_group, chat_id, cooldown=0.0)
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
        # 回复已生成并完成拟人延迟，释放群忙标记（保留一点冷却，避免贴脸追第二条）。
        plugin.release_busy(is_group, chat_id)
        await plugin.persist()