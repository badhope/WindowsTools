"""EventListener 集成测试：人设注入、用户原话记忆、回复质量闸门改写。"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

from langbot_plugin.api.entities import events
from langbot_plugin.api.entities.builtin.platform.message import MessageChain, Plain
from langbot_plugin.api.entities.builtin.provider.message import ContentElement, Message

from components.event_listener.default import DefaultEventListener
from main import BigRobotPersonaPlugin, PERSONA_MARKER, STATE_KEY
from tests.test_plugin import DEFAULT_CFG, FakeHost

_DUMMY = SimpleNamespace(type="Plain", text="默认回复")


def _plain(text):
    return SimpleNamespace(type="Plain", text=text)


class FakeCtx:
    def __init__(self, event):
        self.event = event
        self.prevented = False
        self.replies = []

    def prevent_default(self):
        self.prevented = True

    def prevent_postorder(self):
        pass

    async def reply(self, chain):
        self.replies.append(chain)


def _make(cfg=None):
    host = FakeHost()
    plugin = BigRobotPersonaPlugin()
    plugin._legacy_config = {**DEFAULT_CFG, **(cfg or {})}
    host.attach(plugin)
    listener = DefaultEventListener()
    listener.plugin = plugin
    asyncio.run(listener.initialize())
    return plugin, host, listener


def _call(listener, event_name, event):
    handler = listener.registered_handlers[event_name][0]
    ctx = FakeCtx(event)
    asyncio.run(handler(ctx))
    return ctx


def test_handlers_registered():
    _, _, listener = _make()
    assert events.PromptPreProcessing in listener.registered_handlers
    assert events.NormalMessageResponded in listener.registered_handlers
    assert events.GroupNormalMessageReceived in listener.registered_handlers
    assert events.PersonNormalMessageReceived in listener.registered_handlers


def test_prompt_injection_appends_once():
    plugin, _, listener = _make()
    ev = SimpleNamespace(
        session_name="group_123",
        default_prompt=[Message(role="system", content="你是QQ群里的助手。")],
        prompt=[],
    )
    _call(listener, events.PromptPreProcessing, ev)
    assert PERSONA_MARKER in ev.default_prompt[0].content
    assert "你是「零」。" in ev.default_prompt[0].content
    assert plugin.stats["injected"] == 1
    _call(listener, events.PromptPreProcessing, ev)  # 已带标记 → 跳过
    assert ev.default_prompt[0].content.count(PERSONA_MARKER) == 1
    assert plugin.stats["injected"] == 1


def test_prompt_injection_respects_chat_override_and_off():
    plugin, _, listener = _make()
    plugin.set_chat_persona("group_123", "minimal")
    ev = SimpleNamespace(session_name="group_123", default_prompt=[Message(role="system", content="base")], prompt=[])
    _call(listener, events.PromptPreProcessing, ev)
    assert "你是「剪」。" in ev.default_prompt[0].content

    plugin._legacy_config["inject_enabled"] = False
    ev2 = SimpleNamespace(session_name="group_123", default_prompt=[Message(role="system", content="base")], prompt=[])
    _call(listener, events.PromptPreProcessing, ev2)
    assert ev2.default_prompt[0].content == "base"

    plugin._legacy_config["inject_enabled"] = True
    ev3 = SimpleNamespace(session_name="group_123", default_prompt=None, prompt=[])
    _call(listener, events.PromptPreProcessing, ev3)  # 不应抛
    assert ev3.default_prompt is None


def test_remember_user_message_and_then_rewrite_reply():
    plugin, host, listener = _make()
    host.llm_replies = ["零，值夜班的。有事说事。"]
    ev_in = SimpleNamespace(launcher_type="group", launcher_id=123, sender_id=9,
                            text_message="你是谁", message_chain=[])
    _call(listener, events.GroupNormalMessageReceived, ev_in)
    assert plugin.last_user_text("group_123") == "你是谁"

    ev_out = SimpleNamespace(
        launcher_type="group", launcher_id=123, sender_id=9,
        response_text="作为AI助手，很高兴为您服务。",
        reply_message_chain=MessageChain([Plain(text="作为AI助手，很高兴为您服务。")]),
    )
    ctx = _call(listener, events.NormalMessageResponded, ev_out)
    assert ev_out.response_text == "零，值夜班的。有事说事。"
    assert "零，值夜班的" in str(ev_out.reply_message_chain)
    assert plugin.stats["rewritten"] == 1
    assert ctx.prevented is False


def test_responded_clean_reply_untouched_and_persisted():
    plugin, host, listener = _make()
    ev = SimpleNamespace(launcher_type="person", launcher_id=456, response_text="零，值夜班的。",
                         reply_message_chain=MessageChain([Plain(text="零，值夜班的。")]))
    _call(listener, events.NormalMessageResponded, ev)
    assert ev.response_text == "零，值夜班的。"
    assert plugin.stats["checked"] == 1
    assert STATE_KEY in host.storage  # 统计变化触发落盘


def test_responded_reads_chain_when_response_text_empty():
    plugin, host, listener = _make()
    host.llm_replies = ["零，值夜班的。有事说事。"]
    ev = SimpleNamespace(launcher_type="group", launcher_id=123, response_text="",
                         reply_message_chain=MessageChain([Plain(text="作为AI，我不能发图片")]))
    _call(listener, events.NormalMessageResponded, ev)
    assert ev.response_text == "零，值夜班的。有事说事。"


def test_responded_gate_off_and_empty_noop():
    plugin, _, listener = _make({"gate_mode": "off"})
    ev = SimpleNamespace(launcher_type="group", launcher_id=1, response_text="作为AI",
                         reply_message_chain=None)
    _call(listener, events.NormalMessageResponded, ev)
    assert ev.response_text == "作为AI" and plugin.stats["checked"] == 0

    plugin2, _, listener2 = _make()
    ev2 = SimpleNamespace(launcher_type="group", launcher_id=1, response_text="", reply_message_chain=None)
    _call(listener2, events.NormalMessageResponded, ev2)
    assert plugin2.stats["checked"] == 0


def test_remember_falls_back_to_chain_text_and_empty():
    plugin, _, listener = _make()
    ev = SimpleNamespace(launcher_type="group", launcher_id=5, text_message="", message_chain=[_plain("   "), _plain("帮我算 1+1")])
    _call(listener, events.GroupNormalMessageReceived, ev)
    assert plugin.last_user_text("group_5") == "帮我算 1+1"
    ev2 = SimpleNamespace(launcher_type="group", launcher_id=5, text_message="", message_chain=[])
    _call(listener, events.GroupNormalMessageReceived, ev2)
    assert plugin.last_user_text("group_5") == "帮我算 1+1"


def test_image_only_group_message_attaches_original_image():
    plugin, _, listener = _make()
    img = SimpleNamespace(type="Image", base64="data:image/png;base64,iVBORw0KGgo=")
    ev = SimpleNamespace(
        launcher_type="group", launcher_id=123, sender_id=9, text_message="[Image]",
        message_chain=[img],
        query=SimpleNamespace(user_message=SimpleNamespace(content=[ContentElement.from_text("[attachment att-1: image]")])),
    )
    _call(listener, events.GroupNormalMessageReceived, ev)
    assert isinstance(ev.user_message_alter, list)
    kinds = [el.type for el in ev.user_message_alter]
    assert "image_base64" in kinds
    img_el = next(el for el in ev.user_message_alter if el.type == "image_base64")
    assert img_el.image_base64 == "data:image/png;base64,iVBORw0KGgo="
    texts = "".join(el.text or "" for el in ev.user_message_alter if el.type == "text")
    assert "原图已直接附在下面" in texts and "langbot_read_input_attachment" in texts
    assert plugin.stats["images_attached"] == 1
    # 同一事件再次处理不会重复附加
    _call(listener, events.GroupNormalMessageReceived, ev)
    assert [el.type for el in ev.user_message_alter].count("image_base64") == 1


def test_quoted_image_is_attached_too():
    plugin, _, listener = _make()
    quoted_img = SimpleNamespace(type="Image", base64="data:image/jpeg;base64,QUJD")
    quote = SimpleNamespace(type="Quote", origin=[quoted_img])
    ev = SimpleNamespace(
        launcher_type="group", launcher_id=123, sender_id=9, text_message="这图啥意思",
        message_chain=[_plain("这图啥意思"), quote],
        query=SimpleNamespace(user_message=SimpleNamespace(content=[ContentElement.from_text("这图啥意思")])),
    )
    _call(listener, events.GroupNormalMessageReceived, ev)
    imgs = [el for el in ev.user_message_alter if el.type == "image_base64"]
    assert len(imgs) == 1 and imgs[0].image_base64 == "data:image/jpeg;base64,QUJD"
    assert any(el.type == "text" and "引用里的图" in (el.text or "") for el in ev.user_message_alter)
    assert plugin.stats["images_attached"] == 1


def test_image_attach_can_be_disabled():
    plugin, _, listener = _make({"attach_images_enabled": False})
    img = SimpleNamespace(type="Image", base64="data:image/png;base64,AAAA")
    ev = SimpleNamespace(
        launcher_type="group", launcher_id=123, sender_id=9, text_message="[Image]",
        message_chain=[img],
        query=SimpleNamespace(user_message=SimpleNamespace(content=[ContentElement.from_text("hi")])),
    )
    _call(listener, events.GroupNormalMessageReceived, ev)
    assert not getattr(ev, "user_message_alter", None)
    assert plugin.stats["images_attached"] == 0
