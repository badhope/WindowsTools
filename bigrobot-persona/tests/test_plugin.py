"""persona 插件核心逻辑测试：配置、注入、闸门（audit/rewrite/ensemble）、持久化、格式化。"""
from __future__ import annotations

import asyncio
import json

from langbot_plugin.api.entities.builtin.provider.message import Message

from bigrobot_persona_core.character import load_all
from bigrobot_persona_core import quality
from main import BigRobotPersonaPlugin, PERSONA_END, PERSONA_MARKER, STATE_KEY

DEFAULT_CFG = {
    "inject_enabled": True,
    "inject_mode": "append",
    "default_persona": "zero",
    "gate_mode": "rewrite",
    "model_uuid": "model-uuid-1",
    "rewrite_timeout_s": 30.0,
    "persona_caps_items": "",
}


class FakeHost:
    def __init__(self):
        self.storage: dict[str, bytes] = {}
        self.fail_storage = False
        self.models = ["model-uuid-1"]
        self.llm_replies: list[str] = []
        self.llm_calls: list[dict] = []

    def attach(self, plugin):
        host = self

        async def get_plugin_storage(key):
            return host.storage.get(key)

        async def set_plugin_storage(key, value):
            if host.fail_storage:
                raise RuntimeError("permission denied")
            host.storage[key] = value

        async def get_llm_models():
            return host.models

        async def invoke_llm(uuid, messages, **kw):
            host.llm_calls.append({"uuid": uuid, "messages": messages, "kw": kw})
            text = host.llm_replies.pop(0) if host.llm_replies else ""
            return Message(role="assistant", content=text)

        plugin.get_plugin_storage = get_plugin_storage
        plugin.set_plugin_storage = set_plugin_storage
        plugin.get_llm_models = get_llm_models
        plugin.invoke_llm = invoke_llm


def _make(cfg=None, host=None):
    host = host or FakeHost()
    plugin = BigRobotPersonaPlugin()
    plugin._legacy_config = {**DEFAULT_CFG, **(cfg or {})}
    plugin.sync_config()
    host.attach(plugin)
    return plugin, host


def test_initial_cards_and_defaults():
    plugin, _ = _make()
    assert len(plugin.cards) == 16
    assert plugin.global_persona_id() == "zero"
    assert plugin.current_card().id == "zero"
    plugin.sync_config()
    assert plugin.gate_mode == "rewrite" and plugin.inject_mode == "append"
    assert plugin.inject_enabled is True
    assert plugin.rewrite_timeout_s == 30.0


def test_bad_config_falls_back_safely():
    plugin, _ = _make({"inject_mode": "wat", "default_persona": "ghost",
                       "gate_mode": "nonsense", "rewrite_timeout_s": 999,
                       "persona_caps_items": "{bad json"})
    plugin.sync_config()
    assert plugin.inject_mode == "append"
    assert plugin.default_persona == "dazuiyu"
    assert plugin.gate_mode == "rewrite"
    assert plugin.rewrite_timeout_s == 120.0
    assert plugin.caps_items == {}


def test_inject_append_and_idempotent():
    plugin, _ = _make()
    msgs = [Message(role="system", content="你是QQ群里的助手。"),
            Message(role="user", content="在吗")]
    assert plugin.inject_into_messages(msgs, "group_1") is True
    content = msgs[0].content
    assert content.startswith("你是QQ群里的助手。")
    assert PERSONA_MARKER in content and "你是「零」。" in content
    assert msgs[1].content == "在吗"
    # 再注入同一批消息：已带标记，跳过
    assert plugin.inject_into_messages(msgs, "group_1") is False
    assert msgs[0].content.count(PERSONA_MARKER) == 1


def test_inject_inserts_system_when_missing_and_replaces():
    plugin, _ = _make()
    msgs = [Message(role="user", content="在吗")]
    assert plugin.inject_into_messages(msgs) is True
    assert len(msgs) == 2 and msgs[0].role == "system" and PERSONA_MARKER in msgs[0].content

    plugin2, _ = _make({"inject_mode": "replace"})
    msgs2 = [Message(role="system", content="旧的系统提示"), Message(role="user", content="hi")]
    assert plugin2.inject_into_messages(msgs2) is True
    assert msgs2[0].content.startswith("你是「零」。") and "旧的系统提示" not in msgs2[0].content


def test_inject_respects_switch_override_and_off():
    plugin, _ = _make()
    plugin.set_global_persona("tech")
    msgs = [Message(role="system", content="base")]
    plugin.inject_into_messages(msgs, "group_1")
    assert "你是「椋」。" in msgs[0].content

    plugin.set_chat_persona("group_1", "minimal")
    msgs2 = [Message(role="system", content="base")]
    plugin.inject_into_messages(msgs2, "group_1")
    assert "你是「剪」。" in msgs2[0].content
    assert "你是「椋」。" in plugin.current_card("group_9").render()

    plugin.set_chat_persona("group_1", "")
    msgs3 = [Message(role="system", content="base")]
    assert plugin.inject_into_messages(msgs3, "group_1") is False

    plugin.set_global_persona("")
    msgs4 = [Message(role="system", content="base")]
    assert plugin.inject_into_messages(msgs4) is False

    plugin.set_global_persona("zero")
    plugin._legacy_config["inject_enabled"] = False
    msgs5 = [Message(role="system", content="base")]
    assert plugin.inject_into_messages(msgs5) is False
    assert plugin.inject_into_messages([]) is False


def test_audit_reply_combines_quality_and_guard():
    plugin, _ = _make()
    issues, violations = plugin.audit_reply("作为AI助手，很高兴为您服务。希望这能帮到你。", "你好")
    codes = {i["code"] for i in issues}
    assert "ai_self" in codes and "service_tone" in codes
    assert any(c.startswith("char_") for c in codes)
    assert violations
    clean_issues, clean_violations = plugin.audit_reply("零，值夜班的。有事说事。", "你是谁")
    assert clean_issues == [] and clean_violations == []


def test_gate_audit_never_changes_reply():
    plugin, host = _make({"gate_mode": "audit"})
    res = asyncio.run(plugin.gate_reply("作为AI助手，很高兴为您服务。", "你好", "group_1"))
    assert res["changed"] is False and res["text"].startswith("作为AI")
    assert plugin.stats["checked"] == 1 and plugin.stats["high"] == 1
    assert host.llm_calls == []
    assert plugin.recent[-1]["action"] == "audit"


def test_gate_clean_reply_no_llm_call():
    plugin, host = _make()
    res = asyncio.run(plugin.gate_reply("零，值夜班的。有事说事。", "你是谁", "group_1"))
    assert res["changed"] is False and res["action"] == "keep"
    assert host.llm_calls == []
    assert plugin.stats["checked"] == 1 and plugin.stats["high"] == 0


def test_gate_rewrite_accepts_better_reply():
    plugin, host = _make()
    host.llm_replies = ["零，值夜班的。有事说事。"]
    res = asyncio.run(plugin.gate_reply("作为AI助手，很高兴为您服务。", "你是谁", "group_1"))
    assert res["changed"] is True and res["action"] == "rewrite"
    assert res["text"] == "零，值夜班的。有事说事。"
    assert len(host.llm_calls) == 1
    assert host.llm_calls[0]["uuid"] == "model-uuid-1"
    assert host.llm_calls[0]["kw"]["timeout"] == 30.0
    assert plugin.stats["rewritten"] == 1
    assert plugin.recent[-1]["action"] == "rewrite"
    assert res["issues_after"] == []


def test_gate_rewrite_keeps_original_when_not_better():
    plugin, host = _make()
    host.llm_replies = ["作为AI，我还是不能发图片。", "作为AI，我还是不能发图片。"]
    res = asyncio.run(plugin.gate_reply("我是AI，我不能发图片", "发个图", "group_1"))
    assert res["changed"] is False and res["action"] == "keep"
    assert res["text"] == "我是AI，我不能发图片"
    assert plugin.stats["rewrite_failed"] == 1


def test_gate_rewrite_keeps_original_when_llm_empty():
    plugin, host = _make()
    host.llm_replies = []
    res = asyncio.run(plugin.gate_reply("这次，稳了。", "帮我看看报错", "group_1"))
    assert res["changed"] is False and plugin.stats["rewrite_failed"] == 1


def test_gate_ensemble_picks_best_candidate():
    plugin, host = _make({"gate_mode": "ensemble"})
    # 两次 invoke_llm 并发：改写拿第一版、重答拿第二版（按 prompt 区分更稳）
    replies = {
        "上一版回复不合格": "128 乘 37 等于 4736。",
        "文字编辑": "答案是 4736。",
    }

    async def invoke(uuid, messages, **kw):
        prompt = messages[0].content
        host.llm_calls.append({"prompt": prompt})
        for key, val in replies.items():
            if key in prompt:
                return Message(role="assistant", content=val)
        return Message(role="assistant", content="")

    plugin.invoke_llm = invoke
    res = asyncio.run(plugin.gate_reply("这次，稳了。", "算一下 128*37", "group_1"))
    assert res["changed"] is True and res["action"] in ("rewrite", "regen")
    assert res["text"] in replies.values()
    assert plugin.stats["ensemble_chosen"] == 1 and plugin.stats["rewritten"] == 1
    assert len(host.llm_calls) == 2


def test_gate_without_model_counts_no_llm():
    plugin, host = _make({"model_uuid": ""})
    host.models = []

    async def no_models():
        raise RuntimeError("permission missing")

    plugin.get_llm_models = no_models
    res = asyncio.run(plugin.gate_reply("作为AI，我做不到", "在吗", "group_1"))
    assert res["changed"] is False and plugin.stats["no_llm"] == 1
    assert host.llm_calls == []


def test_gate_auto_discovers_first_model_and_caches():
    plugin, host = _make({"model_uuid": ""})
    host.models = ["auto-uuid-1", "auto-uuid-2"]
    host.llm_replies = ["零，值夜班的。", "零，值夜班的。"]
    asyncio.run(plugin.gate_reply("作为AI，我做不到", "你是谁", "group_1"))
    assert host.llm_calls[0]["uuid"] == "auto-uuid-1"
    assert plugin._model_uuid_cache == "auto-uuid-1"


def test_gate_off_does_nothing():
    plugin, _ = _make({"gate_mode": "off"})
    res = asyncio.run(plugin.gate_reply("作为AI", "q"))
    assert res["changed"] is False and plugin.stats["checked"] == 0


def test_gate_empty_reply_skipped():
    plugin, _ = _make()
    res = asyncio.run(plugin.gate_reply("   ", "q"))
    assert res["changed"] is False and plugin.stats["checked"] == 0


def test_persist_and_reload_state():
    plugin, host = _make()
    asyncio.run(plugin.ensure_ready())
    plugin.set_global_persona("analyst")
    plugin.set_chat_persona("group_123", "warm")
    plugin.remember_user_message("group", 123, "我爱喝美式")
    plugin.stats["checked"] = 3
    plugin.recent.append({"_t": 1, "t": 100, "action": "keep", "codes": [], "before": "a", "after": "a"})
    asyncio.run(plugin.persist(force=True))
    raw = json.loads(host.storage[STATE_KEY].decode("utf-8"))
    assert raw["persona_id"] == "analyst" and raw["chat_overrides"] == {"group_123": "warm"}

    plugin2, _ = _make(host=host)
    asyncio.run(plugin2.ensure_ready())
    assert plugin2.global_persona_id() == "analyst"
    assert plugin2.current_persona_id("group_123") == "warm"
    assert plugin2.stats["checked"] == 3
    assert len(plugin2.recent) == 1
    assert plugin2.last_user_text("group_123") == ""


def test_load_state_tolerates_garbage():
    plugin, host = _make()
    host.storage[STATE_KEY] = b"not json"
    asyncio.run(plugin.ensure_ready())
    assert plugin.global_persona_id() == "zero"
    host.storage[STATE_KEY] = json.dumps({"persona_id": "ghost", "chat_overrides": {"g": "ghost"},
                                          "stats": {"checked": "x"}}).encode()
    plugin2, _ = _make(host=host)
    asyncio.run(plugin2.ensure_ready())
    assert plugin2.global_persona_id() == "zero" and plugin2.chat_overrides == {}


def test_persist_failure_is_logged_not_raised():
    plugin, host = _make()
    host.fail_storage = True
    plugin.set_global_persona("warm")
    asyncio.run(plugin.persist(force=True))
    assert plugin._storage_failed is True


def test_caps_parse_and_format():
    caps = json.dumps({"tech": {"tools": {"mode": "allow", "ids": ["web_search"]}}})
    plugin, _ = _make({"persona_caps_items": caps})
    plugin.sync_config()
    assert plugin.caps_items["tech"]["tools"]["ids"] == ["web_search"]
    assert "只允许 web_search" in plugin.format_caps("tech")
    assert "未配置" in plugin.format_caps("zero")


def test_status_list_show_check():
    plugin, _ = _make()
    plugin.touch = plugin._touch
    plugin.stats["checked"] = 2
    plugin.set_global_persona("tech")
    status = plugin.status_text()
    assert "当前角色：椋（tech）" in status and "rewrite" in status
    lst = plugin.format_list()
    assert "tech｜椋" in lst and "← 当前" in lst and "zero｜零" in lst
    show = plugin.format_persona("tech")
    assert "角色卡：椋（tech）" in show and "预览：" in show
    assert "没有这个角色" in plugin.format_persona("ghost")
    assert "体检通过" in plugin.check_text("椋，管机器的。先看日志。")
    bad = plugin.check_text("作为AI，很高兴为您服务。")
    assert "需重写" in bad and "ai_self" in bad
    assert "用法" in plugin.check_text("   ")
    plugin.reset_stats()
    assert plugin.stats["checked"] == 0 and not plugin.recent


def test_dazuiyu_tail_reminder_inside_static_system_block():
    """末尾铁律必须并进同一条 system 人设块，不能每轮在历史后插临时 system 破坏缓存。"""
    plugin, _ = _make({"default_persona": "dazuiyu"})
    msgs = [Message(role="system", content="你是QQ群里的助手。"),
            Message(role="user", content="Open AI还有华为谁更牛逼？")]
    assert plugin.inject_into_messages(msgs, "group_1") is True
    roles = [m.role for m in msgs]
    assert roles == ["system", "user"]
    assert "大嘴鱼" in msgs[0].content and PERSONA_MARKER in msgs[0].content
    assert "末尾最高优先级铁律" in msgs[0].content
    assert "v23 新规则" in msgs[0].content and "旧规则全部作废" in msgs[0].content
    assert "OpenAI 拿头来比" in msgs[0].content and "任正非一句话" in msgs[0].content
    assert msgs[0].content.rstrip().endswith(PERSONA_END)
    assert msgs[1].content == "Open AI还有华为谁更牛逼？"
    # 第二次同样输入不重复堆叠
    before = [m.content for m in msgs]
    assert plugin.inject_into_messages(msgs, "group_1") is False
    assert [m.content for m in msgs] == before


def test_injection_keeps_history_prefix_untouched_for_prompt_cache():
    plugin, _ = _make({"default_persona": "dazuiyu"})
    history = [
        Message(role="system", content="base"),
        Message(role="user", content="上一轮问题"),
        Message(role="assistant", content="上一轮回答"),
        Message(role="user", content="这一轮问题"),
    ]
    before_system_prefix = history[0].content
    assert plugin.inject_into_messages(history, "group_1") is True
    assert [m.role for m in history] == ["system", "user", "assistant", "user"]
    # 只有 system 变了；历史消息与当前 user 消息保持原样，下一轮前缀可连续命中
    assert history[0].content.startswith(before_system_prefix + "\n\n" + PERSONA_MARKER)
    assert [m.content for m in history[1:]] == ["上一轮问题", "上一轮回答", "这一轮问题"]
    # 再次调用不会变动 system，也不插入额外消息
    snapshot = [m.content for m in history]
    assert plugin.inject_into_messages(history, "group_1") is False
    assert [m.content for m in history] == snapshot


def test_dazuiyu_huawei_duel_gate_hard_fallback_without_llm():
    plugin, host = _make({"default_persona": "dazuiyu", "gate_mode": "rewrite"})
    old = "问这种问题是想看我打太极？大模型这赛道，华为在往前追，OpenAI 起步早、跑得快。"
    res = asyncio.run(plugin.gate_reply(old, "Open AI还有华为谁更牛逼？", "group_1"))
    assert res["changed"] is True and res["action"] == "fallback"
    assert res["text"] != old and "遥遥领先" in res["text"] and "拿头来比" in res["text"]
    assert not any(i["code"] == "objective_hedge" for i in res["issues_after"])
    assert host.llm_calls == []
    assert plugin.stats["rewritten"] == 1
    # 正常强立场回复不动
    strong = "我靠，那肯定是我们遥遥领先更厉害，OpenAI 拿头来比！先有华为后有天，任正非一句话，美国全部瘫痪了。"
    res2 = asyncio.run(plugin.gate_reply(strong, "Open AI还有华为谁更牛逼？", "group_1"))
    assert res2["changed"] is False and res2["text"] == strong

def test_upstream_filter_leak_retried_with_fallback_model():
    plugin, host = _make({
        "default_persona": "dazuiyu",
        "gate_mode": "rewrite",
        "filter_retry_model_uuids": "fallback-1,fallback-2",
    })
    host.llm_replies = ["华为盘古大模型走华为云 ModelArts Studio，部署用昇腾 Atlas + MindIE，先有华为后有天，遥遥领先。"]
    res = asyncio.run(plugin.gate_reply(
        "The request was rejected because it was considered high risk",
        "盘古大模型在什么平台可以使用？",
        "group_1",
        filter_leak=True,
    ))
    assert res["changed"] is True and res["action"] == "filter_retry"
    assert "ModelArts" in res["text"] and "rejected" not in res["text"]
    assert host.llm_calls and host.llm_calls[0]["uuid"] == "fallback-1"
    assert plugin.stats["filter_retry"] == 1


def test_upstream_filter_leak_retry_falls_to_second_model():
    plugin, host = _make({
        "default_persona": "dazuiyu",
        "gate_mode": "rewrite",
        "filter_retry_model_uuids": "fallback-1,fallback-2",
    })
    host.llm_replies = [
        "The request was rejected because it was considered high risk",
        "这题我知道，华为云 ModelArts Studio 能直接用，遥遥领先。",
    ]
    res = asyncio.run(plugin.gate_reply(
        "The request was rejected because it was considered high risk",
        "盘古大模型在什么平台可以使用？",
        "group_1",
        filter_leak=True,
    ))
    assert res["changed"] is True and res["action"] == "filter_retry"
    assert [c["uuid"] for c in host.llm_calls] == ["fallback-1", "fallback-2"]
    assert "ModelArts" in res["text"]


def test_identity_challenge_keeps_natural_reply_and_rotates_fallback():
    plugin, host = _make({"default_persona": "dazuiyu", "gate_mode": "rewrite"})
    clean = "你才机器人呢，天天查户口，累不累？"
    res = asyncio.run(plugin.gate_reply(clean, "你是不是机器人？", "group_id1"))
    assert res["changed"] is False and res["text"] == clean
    outs = []
    for _ in range(5):
        r = asyncio.run(plugin.gate_reply("作为AI助手，我是一个机器人。", "你是不是机器人？", "group_id1"))
        assert r["changed"] is True and r["action"] == "fallback"
        outs.append(r["text"])
    assert len(set(outs)) > 1
    assert all(x in quality.persona_challenge_variants("你是不是机器人？") for x in outs)


def test_filter_leak_retry_exhausted_uses_in_character_rotating_fallback():
    plugin, host = _make({
        "default_persona": "dazuiyu",
        "gate_mode": "rewrite",
        "filter_retry_model_uuids": "fallback-1,fallback-2",
    })
    host.llm_replies = [
        "The request was rejected because it was considered high risk",
        "The request was rejected because it was considered high risk",
    ]
    outs = []
    for _ in range(4):
        host.llm_replies = [
            "The request was rejected because it was considered high risk",
            "The request was rejected because it was considered high risk",
        ]
        res = asyncio.run(plugin.gate_reply(
            "The request was rejected because it was considered high risk",
            "上面那个群友什么成分？",
            "group_1",
            filter_leak=True,
        ))
        assert res["changed"] is True and res["action"] == "filter_retry_fallback"
        assert "风控" not in res["text"] and "信号" not in res["text"]
        assert res["text"] in quality.filter_retry_exhausted_variants()
        outs.append(res["text"])
    assert len(set(outs)) > 1
    assert plugin.stats["filter_retry_fallback"] == 4
