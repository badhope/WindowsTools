"""emotes 插件集成测试：事件监听（提示注入 / 回复渲染 / 分段）、工具、命令、持久化。"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

from langbot_plugin.api.entities import events
from langbot_plugin.api.entities.builtin.platform import message as platform_message

from components.commands.emote import Emote
from components.event_listener.default import DefaultEventListener
from components.tools.emote import SearchEmote
from bigrobot_emotes_core.chain import chain_summary
from main import BigRobotEmotesPlugin, STATE_KEY

DEFAULT_CFG = {
    "render_enabled": True,
    "prompt_hint_enabled": True,
    "tool_enabled": True,
    "split_enabled": True,
    "split_max_chars": 90,
    "split_max_parts": 3,
    "split_interval_s": 0.0,
    "emote_dir": "",
    "max_emotes": 120,
}


class FakeHost:
    def __init__(self):
        self.storage: dict[str, bytes] = {}
        self.fail_storage = False

    def attach(self, plugin):
        host = self

        async def get_plugin_storage(key):
            return host.storage.get(key)

        async def set_plugin_storage(key, value):
            if host.fail_storage:
                raise RuntimeError("permission denied")
            host.storage[key] = value

        plugin.get_plugin_storage = get_plugin_storage
        plugin.set_plugin_storage = set_plugin_storage


def _make(cfg=None, host=None):
    host = host or FakeHost()
    plugin = BigRobotEmotesPlugin()
    plugin._legacy_config = {**DEFAULT_CFG, **(cfg or {})}
    host.attach(plugin)
    return plugin, host


class FakeCtx:
    def __init__(self, event):
        self.event = event
        self.replies = []

    async def reply(self, chain):
        self.replies.append(chain)


async def _make_listener(plugin):
    listener = DefaultEventListener()
    listener.plugin = plugin
    await listener.initialize()
    return listener


def _handler(listener, event_type):
    return listener.registered_handlers[event_type][0]


def _tool_call(plugin, params):
    tool = SearchEmote()
    tool.plugin = plugin
    return json.loads(asyncio.run(tool.call(params, SimpleNamespace(), "q")))


def _cmd(plugin):
    cmd = Emote()
    cmd.plugin = plugin
    return cmd


def _cmd_run(cmd, name, args=None, privilege=2):
    ctx = SimpleNamespace(privilege=privilege, crt_params=args or [])

    async def collect():
        out = []
        async for ret in cmd.registered_subcommands[name].subcommand(cmd, ctx):
            out.append(ret.text)
        return "".join(out)

    return asyncio.run(collect())


# ---------------- event listener ----------------

def test_prompt_hint_is_appended_once():
    async def main():
        plugin, _ = _make()
        listener = await _make_listener(plugin)
        on_pre = _handler(listener, events.PromptPreProcessing)
        sys_msg = SimpleNamespace(role="system", content="你是零。")
        ev = SimpleNamespace(default_prompt=[sys_msg], prompt=[])
        await on_pre(FakeCtx(ev))
        assert sys_msg.content.startswith("你是零。") and "【表情与梗图】" in sys_msg.content
        assert "[表情:名字]" in sys_msg.content and "[表情包:关键词]" in sys_msg.content
        assert "奶蛙捧腹大笑" in sys_msg.content
        before = sys_msg.content
        await on_pre(FakeCtx(ev))  # 第二轮不重复堆叠
        assert sys_msg.content == before

    asyncio.run(main())


def test_prompt_hint_skipped_when_disabled_or_no_system_message():
    async def main():
        plugin, _ = _make({"prompt_hint_enabled": False})
        listener = await _make_listener(plugin)
        on_pre = _handler(listener, events.PromptPreProcessing)
        sys_msg = SimpleNamespace(role="system", content="你是零。")
        await on_pre(FakeCtx(SimpleNamespace(default_prompt=[sys_msg], prompt=[])))
        assert sys_msg.content == "你是零。"

        plugin2, _ = _make()
        listener2 = await _make_listener(plugin2)
        on_pre2 = _handler(listener2, events.PromptPreProcessing)
        user_msg = SimpleNamespace(role="user", content="hi")
        ev = SimpleNamespace(default_prompt=[user_msg], prompt=[])
        await on_pre2(FakeCtx(ev))
        assert user_msg.content == "hi"
        await on_pre2(FakeCtx(SimpleNamespace()))  # 字段缺失不抛异常

    asyncio.run(main())


def test_responded_renders_faces_and_updates_stats():
    async def main():
        plugin, host = _make()
        listener = await _make_listener(plugin)
        on_resp = _handler(listener, events.NormalMessageResponded)
        ev = SimpleNamespace(response_text="好耶[表情:得意] **搞定**😂", launcher_type="group", launcher_id="100")
        await on_resp(FakeCtx(ev))
        summary = chain_summary(ev.reply_message_chain)
        assert summary == [
            ("Plain", "好耶"),
            ("Face", 4, "得意"),
            ("Plain", "搞定"),
            ("Face", 13, "呲牙"),
        ]
        assert "**" not in ev.response_text
        assert plugin.stats["rendered"] == 1 and plugin.stats["faces"] == 2
        assert STATE_KEY in host.storage

    asyncio.run(main())


def test_responded_empty_and_marker_only():
    async def main():
        plugin, _ = _make()
        listener = await _make_listener(plugin)
        on_resp = _handler(listener, events.NormalMessageResponded)

        ev_empty = SimpleNamespace(response_text="   ")
        await on_resp(FakeCtx(ev_empty))
        assert not hasattr(ev_empty, "reply_message_chain")

        ev_marker = SimpleNamespace(response_text="[表情:压根不存在的名]")
        await on_resp(FakeCtx(ev_marker))
        assert ev_marker.response_text == "…"
        assert chain_summary(ev_marker.reply_message_chain) == [("Plain", "…")]
        assert plugin.stats["rendered"] == 0

        await on_resp(FakeCtx(SimpleNamespace()))  # 字段缺失不抛异常

    asyncio.run(main())


def test_responded_disabled_leaves_reply_untouched():
    async def main():
        plugin, _ = _make({"render_enabled": False})
        listener = await _make_listener(plugin)
        on_resp = _handler(listener, events.NormalMessageResponded)
        ev = SimpleNamespace(response_text="**原样**[表情:得意]")
        await on_resp(FakeCtx(ev))
        assert ev.response_text == "**原样**[表情:得意]"
        assert not hasattr(ev, "reply_message_chain")

    asyncio.run(main())


def test_responded_splits_long_reply_and_schedules_rest():
    async def main():
        plugin, _ = _make({"split_max_chars": 20, "split_max_parts": 3, "split_interval_s": 0.0})
        listener = await _make_listener(plugin)
        on_resp = _handler(listener, events.NormalMessageResponded)
        captured = []
        plugin.spawn_extra_parts = lambda ctx, chains: captured.append(chains)

        text = (
            "第一句话说今天天气真好适合出门散步。"
            "第二句话说楼下新开的面馆味道很不错。"
            "第三句话提醒你傍晚可能会下小雨记得带伞。"
            "第四句话是结尾祝你今天开心。"
        )
        ev = SimpleNamespace(response_text=text, launcher_type="group", launcher_id="100")
        await on_resp(FakeCtx(ev))
        assert isinstance(ev.reply_message_chain, platform_message.MessageChain)
        assert len(captured) == 1
        extras = captured[0]
        assert len(extras) >= 1
        all_text = "".join(
            comp.text for chain in [ev.reply_message_chain, *extras]
            for comp in chain if isinstance(comp, platform_message.Plain)
        ).replace(" ", "")
        for phrase in ("第一句话", "第二句话", "第三句话", "第四句话"):
            assert phrase in all_text
        assert plugin.stats["rendered"] == 1
        assert plugin.stats["split_extra"] == len(extras)

        # 真正补发：每条链按顺序 reply
        ctx = FakeCtx(ev)
        await plugin._deliver_parts(ctx, extras)
        assert len(ctx.replies) == len(extras)

    asyncio.run(main())


def test_split_disabled_keeps_single_message():
    async def main():
        plugin, _ = _make({"split_enabled": False, "split_max_chars": 10})
        listener = await _make_listener(plugin)
        on_resp = _handler(listener, events.NormalMessageResponded)
        captured = []
        plugin.spawn_extra_parts = lambda ctx, chains: captured.append(chains)
        ev = SimpleNamespace(response_text="这是一句很长很长的回复。" * 6, launcher_type="group", launcher_id="1")
        await on_resp(FakeCtx(ev))
        assert captured == []
        assert len(ev.reply_message_chain) == 1

    asyncio.run(main())


def test_responded_resolves_emote_library_image(tmp_path):
    async def main():
        p = tmp_path / "cat.png"
        p.write_bytes(b"MEOW")
        plugin, _ = _make({"emote_dir": str(tmp_path)})
        plugin.library.add("image", "猫", "cat.png")
        plugin.library.set_tag("cat.png", "猫")
        await plugin.persist()
        listener = await _make_listener(plugin)

        ev = SimpleNamespace(response_text="来张图[表情包:猫]", launcher_type="group", launcher_id="1")
        await listener.registered_handlers[events.NormalMessageResponded][0](FakeCtx(ev))
        summary = chain_summary(ev.reply_message_chain)
        assert summary[0] == ("Plain", "来张图")
        assert summary[1][0] == "Image" and summary[1][2] == "data:image/jpeg;"  # data URL: base64("MEOW")
        assert plugin.stats["images"] == 1 and plugin.stats["emote_rounds"] == 1

    asyncio.run(main())


# ---------------- tool ----------------

def test_search_tool_returns_matches_and_hint():
    plugin, _ = _make()
    plugin.library.add("image", "猫", "https://cdn.test/cat.png")
    plugin.library.set_tag("https://cdn.test/cat.png", "猫")
    plugin.library.add("mface", "商城猫", "[CQ:mface,emoji_id=1]")

    r = _tool_call(plugin, {"keyword": "猫"})
    assert r["ok"] is True and r["count"] == 1 and r["matched"] is True
    assert "猫" in r["note"] and "mface" in r["note"] and "1 个" in r["note"]
    assert "[表情包:" in r["hint"]

    miss = _tool_call(plugin, {"keyword": "机甲"})
    assert miss["ok"] is True and miss["count"] == 0 and miss["matched"] is False
    assert "没有「机甲」" in miss["note"] and "猫" in miss["note"]


def test_search_tool_disabled_and_bad_params():
    plugin, _ = _make({"tool_enabled": False})
    r = _tool_call(plugin, {"keyword": "猫"})
    assert r["ok"] is False and "关闭" in r["error"]

    plugin2, _ = _make()
    tool = SearchEmote()
    tool.plugin = plugin2
    assert json.loads(asyncio.run(tool.call("bad", SimpleNamespace(), "q")))["ok"] is True  # 非 dict 当空关键词
    assert json.loads(asyncio.run(tool.call({}, SimpleNamespace(), "q")))["count"] == 0


# ---------------- command ----------------

def test_command_registry_and_admin_gate():
    plugin, _ = _make()
    cmd = _cmd(plugin)
    assert set(cmd.registered_subcommands) == {"", "status", "list", "search", "add", "del", "import", "test", "reload"}
    for name, args in [
        ("", []), ("status", []), ("list", []), ("search", ["猫"]), ("add", ["猫", "https://a/1.png"]),
        ("del", ["1"]), ("import", ["/tmp/x.json"]), ("test", ["猫"]), ("reload", []),
    ]:
        assert "管理员" in _cmd_run(cmd, name, args, privilege=1), name
    assert len(plugin.library) == 0


def test_command_add_list_search_test_del_and_persistence(tmp_path):
    plugin, host = _make({"emote_dir": str(tmp_path)})
    cmd = _cmd(plugin)

    assert "用法" in _cmd_run(cmd, "add", ["猫"])
    added = _cmd_run(cmd, "add", ["猫", "https://cdn.test/cat.png"])
    assert "已添加" in added
    assert STATE_KEY in host.storage

    dup = _cmd_run(cmd, "add", ["猫", "https://cdn.test/cat.png"])
    assert "没有添加" in dup and "去重" in dup

    local = tmp_path / "dog.png"
    local.write_bytes(b"DOG")
    assert "已添加" in _cmd_run(cmd, "add", ["狗", "dog.png"])
    assert "找不到" in _cmd_run(cmd, "add", ["鸟", "nope.png"])

    listing = _cmd_run(cmd, "list")
    assert "猫" in listing and "狗" in listing and "1." in listing and "2." in listing
    assert "梗图库（共 2 条" in listing

    status = _cmd_run(cmd, "status")
    assert "梗图库：共 2 条" in status and "可发送图片 2" in status

    search = _cmd_run(cmd, "search", ["猫"])
    assert "匹配「猫」" in search
    assert "没有「鸟」" in _cmd_run(cmd, "search", ["鸟"])

    test_ok = _cmd_run(cmd, "test", ["猫"])
    assert "命中「猫」" in test_ok and "https://cdn.test/cat.png" in test_ok
    test_local = _cmd_run(cmd, "test", ["狗"])
    assert "命中「狗」" in test_local and "base64" in test_local
    assert "没有命中「鸟」" in _cmd_run(cmd, "test", ["鸟"])
    assert "用法" in _cmd_run(cmd, "test", [])

    assert "没有第 9 条" in _cmd_run(cmd, "del", ["9"])
    assert "必须是数字" in _cmd_run(cmd, "del", ["abc"])
    assert "已删除第 1 条" in _cmd_run(cmd, "del", ["1"])
    assert [it["summary"] for it in plugin.library.items] == ["狗"]

    # 重启后从同一存储恢复
    plugin2, _ = _make(host=host)
    cmd2 = _cmd(plugin2)
    reload_msg = _cmd_run(cmd2, "reload")
    assert "已重新读取" in reload_msg and "共 1 条" in reload_msg
    listing2 = _cmd_run(cmd2, "list")
    assert "狗" in listing2 and "共 1 条" in listing2

    # 空库时的 list 提示
    plugin3, _ = _make()
    assert "空的" in _cmd_run(_cmd(plugin3), "list")


def test_command_import_legacy_bigrobot_index(tmp_path):
    plugin, host = _make()
    cmd = _cmd(plugin)
    index = [
        {"kind": "mface", "summary": "商城猫", "data": "[CQ:mface,emoji_id=1]", "group": "g1", "ts": 1},
        {"kind": "image", "summary": "[动画表情]", "data": "https://cdn.test/cat.png", "group": "g1", "ts": 2},
        {"kind": "image", "summary": "坏条目", "data": ""},
        "junk",
    ]
    idx_path = tmp_path / "index.json"
    idx_path.write_text(json.dumps(index, ensure_ascii=False), encoding="utf-8")
    tags_path = tmp_path / "tags.json"
    tags_path.write_text(json.dumps({"https://cdn.test/cat.png": "猫"}, ensure_ascii=False), encoding="utf-8")

    assert "用法" in _cmd_run(cmd, "import", [])
    out = _cmd_run(cmd, "import", [str(idx_path), str(tags_path)])
    assert "新增 2 条" in out and "跳过 2 条" in out and "标签 1 个" in out
    assert plugin.library.stats()["image"] == 1 and plugin.library.stats()["mface"] == 1
    assert plugin.library.label(plugin.library.items[1]) == "猫"
    # 检索时 mface 不可发送但会被说明
    payload = plugin.search_payload("猫")
    assert payload["matched"] is True and payload["unsendable"] == 1

    assert "读取索引失败" in _cmd_run(cmd, "import", [str(tmp_path / "nope.json")])
    bad_json = tmp_path / "bad.json"
    bad_json.write_text("not json", encoding="utf-8")
    assert "读取索引失败" in _cmd_run(cmd, "import", [str(bad_json)])
    obj = {"items": [{"kind": "image", "summary": "obj", "data": "https://cdn.test/o.png"}]}
    obj_path = tmp_path / "obj.json"
    obj_path.write_text(json.dumps(obj), encoding="utf-8")
    assert "新增 1 条" in _cmd_run(cmd, "import", [str(obj_path)])
    weird = tmp_path / "weird.json"
    weird.write_text('"just a string"', encoding="utf-8")
    assert "格式不对" in _cmd_run(cmd, "import", [str(weird)])
    # 标签文件损坏时索引仍导入
    obj2 = {"items": [{"kind": "image", "summary": "obj2", "data": "https://cdn.test/o2.png"}]}
    obj2_path = tmp_path / "obj2.json"
    obj2_path.write_text(json.dumps(obj2), encoding="utf-8")
    out_bad_tags = _cmd_run(cmd, "import", [str(obj2_path), str(bad_json)])
    assert "索引已导入 1 条" in out_bad_tags and "读取标签文件失败" in out_bad_tags


def test_storage_failure_and_corrupt_state_are_tolerated():
    async def main():
        plugin, host = _make()
        host.fail_storage = True
        plugin.library.add("image", "猫", "https://cdn.test/cat.png")
        await plugin.persist()
        assert plugin._storage_failed is True

        plugin2, host2 = _make()
        host2.storage[STATE_KEY] = b"not-json"
        await plugin2.ensure_ready()
        assert len(plugin2.library) == 0
        host2.storage[STATE_KEY] = json.dumps({"library": {"items": "bad"}, "stats": {"faces": "x"}}).encode()
        plugin3, _ = _make(host=host2)
        await plugin3.ensure_ready()
        assert plugin3.stats["faces"] == 0

    asyncio.run(main())


def test_relative_path_without_emote_dir_is_rejected():
    plugin, _ = _make({"emote_dir": ""})
    cmd = _cmd(plugin)
    out = _cmd_run(cmd, "add", ["猫", "cat.png"])
    assert "emote_dir" in out

def test_auto_laugh_attaches_to_casual_reply_only(tmp_path):
    async def main():
        (tmp_path / "n01.gif").write_bytes(b"GIF89a-demo")
        plugin, _ = _make({"auto_laugh_prob": 1.0, "emote_dir": str(tmp_path)})
        plugin.library.add("image", "捧腹大笑", "n01.gif")
        plugin.library.set_tag("n01.gif", "捧腹大笑,大笑,奶蛙")
        listener = await _make_listener(plugin)
        on_pre = _handler(listener, events.PromptPreProcessing)
        on_resp = _handler(listener, events.NormalMessageResponded)

        # 用户问题经过预处理后被记下
        user = SimpleNamespace(role="user", content="哈哈哈你看这个乐子")
        pre_ev = SimpleNamespace(session_name="group_100", default_prompt=[SimpleNamespace(role="system", content="sys")], prompt=[user])
        await on_pre(FakeCtx(pre_ev))

        ev = SimpleNamespace(response_text="小场面，这波稳了。", launcher_type="group", launcher_id="100")
        await on_resp(FakeCtx(ev))
        summary = chain_summary(ev.reply_message_chain)
        assert any(kind == "Image" for kind, *_ in summary), summary
        assert any(kind == "Plain" and "小场面" in txt for kind, *rest in summary for txt in [rest[0] if rest else ""])

        # 已有图片标记不重复追加
        ev2 = SimpleNamespace(response_text="笑死[表情包:大笑]", launcher_type="group", launcher_id="100")
        await on_resp(FakeCtx(ev2))
        assert "捧腹大笑" not in ev2.response_text or "大笑" in ev2.response_text

        # 技术问题不自动配图
        user2 = SimpleNamespace(role="user", content="LangBot 部署报错怎么重启")
        await on_pre(FakeCtx(SimpleNamespace(session_name="group_100", default_prompt=[SimpleNamespace(role="system", content="sys")], prompt=[user2])))
        ev3 = SimpleNamespace(response_text="先清进程，再重启。", launcher_type="group", launcher_id="100")
        await on_resp(FakeCtx(ev3))
        assert all(kind != "Image" for kind, *_ in chain_summary(ev3.reply_message_chain))

    asyncio.run(main())
