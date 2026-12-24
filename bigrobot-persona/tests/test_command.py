"""/persona 命令单测。"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

from components.commands.persona import Persona
from main import BigRobotPersonaPlugin
from tests.test_plugin import DEFAULT_CFG, FakeHost

SESSION = SimpleNamespace(launcher_type="group", launcher_id="2001")


def _make(cfg=None):
    host = FakeHost()
    plugin = BigRobotPersonaPlugin()
    plugin._legacy_config = {**DEFAULT_CFG, **(cfg or {})}
    plugin.sync_config()
    host.attach(plugin)
    cmd = Persona()
    cmd.plugin = plugin
    return cmd, plugin, host


def _run(cmd, name, privilege=2, args=None, session=SESSION):
    async def collect():
        ctx = SimpleNamespace(privilege=privilege, crt_params=args or [], session=session)
        gen = cmd.registered_subcommands[name].subcommand(cmd, ctx)
        out = []
        async for ret in gen:
            out.append(ret.text)
        return "".join(out)

    return asyncio.run(collect())


def test_subcommands_registered():
    cmd, _, _ = _make()
    assert set(cmd.registered_subcommands) == {
        "", "status", "list", "show", "use", "off", "on", "clear", "check", "stats", "reset-stats", "caps"
    }
    assert cmd.registered_subcommands["use"].aliases == ["u"]
    assert cmd.registered_subcommands["list"].aliases == ["ls"]
    assert cmd.registered_subcommands["check"].aliases == ["c"]


def test_admin_required_for_all():
    cmd, plugin, _ = _make()
    for name in cmd.registered_subcommands:
        if name == "":
            continue
        text = _run(cmd, name, privilege=1, args=["zero"])
        assert "管理员" in text, name
    assert "管理员" in _run(cmd, "", privilege=0)
    assert plugin.global_persona_id() == "zero"


def test_status_and_list_and_show():
    cmd, _, _ = _make()
    assert "BigRobot Persona" in _run(cmd, "status")
    assert "BigRobot Persona" in _run(cmd, "")
    lst = _run(cmd, "list")
    assert "dazuiyu｜大嘴鱼" in lst and "zero｜零" in lst and "tech｜椋" in lst
    show = _run(cmd, "show", args=["tech"])
    assert "角色卡：椋（tech）" in show
    assert "没有这个角色" in _run(cmd, "show", args=["ghost"])
    assert "角色卡：零" in _run(cmd, "show", args=[])


def test_use_global_and_here():
    cmd, plugin, host = _make()
    assert "没有这个角色" in _run(cmd, "use", args=["ghost"])
    text = _run(cmd, "use", args=["tech"])
    assert "全局切换到「椋」" in text
    assert plugin.global_persona_id() == "tech"
    assert plugin.chat_overrides == {}
    assert STATE_KEY_PRESENT(host)

    text = _run(cmd, "use", args=["warm", "here"])
    assert "本会话已切换到「满」" in text
    assert plugin.chat_overrides == {"group_2001": "warm"}
    assert plugin.current_persona_id("group_2001") == "warm"
    assert plugin.current_persona_id("group_9999") == "tech"

    # 没有 session 时 here 应拒绝而不是崩
    cmd2, plugin2, _ = _make()
    text = _run(cmd2, "use", args=["warm", "here"], session=None)
    assert "拿不到当前会话标识" in text and plugin2.chat_overrides == {}


def STATE_KEY_PRESENT(host) -> bool:
    return any(k == "bigrobot_persona_state_v1" for k in host.storage)


def test_clear_chat_and_global_and_off_on():
    cmd, plugin, _ = _make()
    assert "没有单独设置" in _run(cmd, "clear")
    _run(cmd, "use", args=["warm", "here"])
    assert "已清除本会话" in _run(cmd, "clear")
    assert plugin.chat_overrides == {}
    _run(cmd, "use", args=["tech"])
    assert "已恢复默认角色" in _run(cmd, "clear", args=["global"])
    assert plugin.global_persona_id() == "zero"

    assert "已关闭人设注入" in _run(cmd, "off")
    assert plugin.global_persona_id() == ""
    assert "已启用默认角色「零」" in _run(cmd, "on")
    assert plugin.global_persona_id() == "zero"


def test_check_and_stats_and_reset():
    cmd, plugin, _ = _make()
    assert "用法" in _run(cmd, "check", args=[])
    good = _run(cmd, "check", args=["零，值夜班的。", "有事说事。"])
    assert "体检通过" in good
    bad = _run(cmd, "check", args=["作为AI，很高兴为您服务。"])
    assert "需重写" in bad and "ai_self" in bad
    plugin.stats["checked"] = 5
    plugin.recent.append({"t": 1, "action": "keep", "codes": [], "before": "x"})
    assert "体检 5 条" in _run(cmd, "stats")
    assert "已清空" in _run(cmd, "reset-stats")
    assert plugin.stats["checked"] == 0


def test_caps_command():
    caps = '{"tech": {"tools": {"mode": "allow", "ids": ["web_search"]}}}'
    cmd, plugin, _ = _make({"persona_caps_items": caps})
    _run(cmd, "use", args=["tech"])
    text = _run(cmd, "caps")
    assert "只允许 web_search" in text
    assert "未配置" in _run(cmd, "caps", args=["zero"])
