"""relations 事件监听：群聊最近背景采集 + 用户消息尾部注入（system 不变）。"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

from langbot_plugin.api.entities import events
from langbot_plugin.api.entities.builtin.provider.message import ContentElement

from components.event_listener.default import DefaultEventListener
from main import BigRobotRelationsPlugin, RELATIONS_MARKER


class FakeCtx:
    def __init__(self, event):
        self.event = event


def _listener(plugin):
    listener = DefaultEventListener()
    listener.plugin = plugin
    asyncio.run(listener.initialize())
    return listener


def _call(listener, event_name, event):
    handler = list_listener_handler(listener, event_name)
    handler(FakeCtx(event))


def list_listener_handler(listener, event_name):
    handler = listener.registered_handlers[event_name][0]
    return lambda ctx: asyncio.run(handler(ctx))


def _plain(text):
    return SimpleNamespace(type="Plain", text=text)


def _group_msg(uid, name, chain, gid="100"):
    return SimpleNamespace(
        launcher_type="group", launcher_id=gid, sender_id=uid,
        message_chain=chain,
        message_event=SimpleNamespace(sender=SimpleNamespace(id=uid, member_name=name, special_title=""),
                                      group=SimpleNamespace(id=gid, name="测试群")),
    )


def test_ambient_group_message_recorded_and_injected_at_tail(plugin):
    listener = _listener(plugin)
    _call(listener, events.GroupMessageReceived, _group_msg("2001", "阿城", [_plain("今晚开黑吗")]))
    # 机器人自己的消息不记
    _call(listener, events.GroupMessageReceived, _group_msg("3876137118", "大嘴鱼", [_plain("我不去")]))
    # 带 @ 机器人 的触发消息不记进背景，避免重复
    _call(listener, events.GroupMessageReceived, _group_msg("2002", "小李", [
        SimpleNamespace(type="At", target="3876137118"), _plain("你怎么看")
    ]))
    rows = plugin.store.recent["100"]
    assert [r["text"] for r in rows] == ["今晚开黑吗"]

    ev = _group_msg("2001", "阿城", [_plain("你怎么看")])
    ev.text_message = "你怎么看"
    ev.query = SimpleNamespace(user_message=SimpleNamespace(content=[ContentElement.from_text("你怎么看")]))
    _call(listener, events.GroupNormalMessageReceived, ev)
    text_els = [el.text or "" for el in ev.user_message_alter if el.type == "text"]
    joined = "\n".join(text_els)
    assert text_els[0].startswith("[群友·阿城] 你怎么看")
    assert RELATIONS_MARKER in joined
    assert "【最近群聊" in joined and "今晚开黑吗" in joined
    # system 提示不被触碰：关系插件不再注册 PromptPreProcessing
    assert events.PromptPreProcessing not in listener.registered_handlers


def test_trigger_handler_preserves_existing_image_elements(plugin):
    listener = _listener(plugin)
    img = ContentElement.from_image_base64("data:image/png;base64,AAAA")
    ev = _group_msg("2001", "阿城", [_plain("看这图")])
    ev.text_message = "看这图"
    ev.query = SimpleNamespace(user_message=SimpleNamespace(content=[ContentElement.from_text("看这图"), img]))
    _call(listener, events.GroupNormalMessageReceived, ev)
    kinds = [el.type for el in ev.user_message_alter]
    assert "image_base64" in kinds
    assert ev.user_message_alter[0].text.startswith("[群友·阿城] 看这图")
    # 图片元素未被覆盖/丢失
    assert any(el.type == "image_base64" and el.image_base64 == "data:image/png;base64,AAAA"
               for el in ev.user_message_alter)


def test_private_injection_has_no_group_speaker_prefix(plugin):
    listener = _listener(plugin)
    ev = SimpleNamespace(
        launcher_type="person", launcher_id="3383432254", sender_id="3383432254", text_message="在吗",
        message_chain=[_plain("在吗")],
        message_event=SimpleNamespace(sender=SimpleNamespace(id="3383432254", nickname="熊泽城")),
        query=SimpleNamespace(user_message=SimpleNamespace(content=[ContentElement.from_text("在吗")])),
    )
    _call(listener, events.PersonNormalMessageReceived, ev)
    text = "\n".join(el.text or "" for el in ev.user_message_alter if el.type == "text")
    assert "在吗" in text and "私聊印象" in text
    assert "[群友·" not in text
