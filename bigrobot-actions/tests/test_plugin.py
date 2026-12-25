"""插件宿主集成测试：工具组件、/actions 命令、插件 KV 持久化，全部走真实类。"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

from components.commands.actions import Actions
from components.tools.action import BigRobotAction
from main import BigRobotActionsPlugin, STATE_KEY

DEFAULT_CFG = {
    "tool_enabled": True,
    "deployment_tier": 1,
    "allow_tier3": False,
    "authorized_qq": "10001",
    "t1_allowlist": "send_message",
    "l2_enabled": False,
    "approval_ttl_s": 300,
    "max_audit_entries": 2000,
}


class FakeHost:
    def __init__(self):
        self.storage: dict[str, bytes] = {}
        self.api_calls: list[tuple] = []
        self.sent: list[tuple] = []
        self.fail_storage = False

    def attach(self, plugin: BigRobotActionsPlugin) -> None:
        host = self

        async def get_plugin_storage(key):
            return host.storage.get(key)

        async def set_plugin_storage(key, value):
            if host.fail_storage:
                raise RuntimeError("permission denied")
            host.storage[key] = value

        async def call_platform_api(bot_uuid, action, params):
            host.api_calls.append((bot_uuid, action, dict(params)))
            if action == "get_group_list":
                return {"groups": [{"group_id": 100, "group_name": "测试群"}]}
            if action == "call_platform_api":
                return {"retcode": 0, "data": {"user_id": 888, "nickname": "bot"}}
            return {"ok": True, "action": action}

        async def send_message(bot_uuid, target_type, target_id, chain):
            host.sent.append((bot_uuid, target_type, target_id, chain))
            return {"message_id": 42}

        plugin.get_plugin_storage = get_plugin_storage
        plugin.set_plugin_storage = set_plugin_storage
        plugin.call_platform_api = call_platform_api
        plugin.send_message = send_message


def _make(cfg: dict | None = None, host: FakeHost | None = None):
    host = host or FakeHost()
    plugin = BigRobotActionsPlugin()
    plugin._legacy_config = {**DEFAULT_CFG, **(cfg or {})}
    host.attach(plugin)
    plugin.host = host  # 测试句柄
    return plugin, host


class FakeSession:
    def __init__(self, sender_id="10001", bot_uuid="bot-1"):
        self.sender_id = sender_id
        self.bot_uuid = bot_uuid
        self.launcher_type = "group"
        self.launcher_id = "100"


def _tool_call(plugin, action, params=None, session=None):
    tool = BigRobotAction()
    tool.plugin = plugin
    payload = {"action": action}
    if params is not None:
        payload["params"] = params
    raw = asyncio.run(tool.call(payload, session or FakeSession(), "q1"))
    return json.loads(raw)


def _cmd(plugin=None):
    cmd = Actions()
    if plugin is not None:
        cmd.plugin = plugin
    return cmd


def _cmd_run(cmd, name, args=None, privilege=2, sender="10001", bot_uuid="bot-1"):
    ctx = SimpleNamespace(
        privilege=privilege,
        crt_params=args or [],
        sender_id=sender,
        session=SimpleNamespace(bot_uuid=bot_uuid),
    )

    async def collect():
        out = []
        async for ret in cmd.registered_subcommands[name].subcommand(cmd, ctx):
            out.append(ret.text)
        return "".join(out)

    return asyncio.run(collect())


# ---------------- tool ----------------

def test_tool_registry_and_adapter_kinds():
    plugin, host = _make()

    # adapter 直调：get_group_list
    r = _tool_call(plugin, "get_group_list")
    assert r["status"] == "executed"
    assert r["result"] == {"groups": [{"group_id": 100, "group_name": "测试群"}]}
    assert host.api_calls[-1] == ("bot-1", "get_group_list", {})

    # raw 白名单：get_login_info → call_platform_api
    r2 = _tool_call(plugin, "get_login_info")
    assert r2["status"] == "executed"
    assert host.api_calls[-1] == ("bot-1", "call_platform_api", {"action": "get_login_info", "params": {}})

    # local：now 不经过宿主
    before = len(host.api_calls)
    r3 = _tool_call(plugin, "now")
    assert r3["status"] == "executed" and "iso" in r3["result"]
    assert len(host.api_calls) == before


def test_tool_send_message_goes_through_send_message_api():
    plugin, host = _make()
    r = _tool_call(plugin, "send_message", {"target_type": "group", "target_id": "123", "message": "你好"})
    assert r["status"] == "executed" and r["result"] == {"message_id": 42}
    bot_uuid, target_type, target_id, chain = host.sent[0]
    assert (bot_uuid, target_type, target_id) == ("bot-1", "group", "123")
    assert [c.text for c in chain] == ["你好"]


def test_tool_unknown_and_bad_params_return_json_errors():
    plugin, _ = _make()
    r = _tool_call(plugin, "not_an_action")
    assert r["status"] == "denied" and "未注册" in r["error"]

    tool = BigRobotAction()
    tool.plugin = plugin
    bad = json.loads(asyncio.run(tool.call({"action": "get_group_info", "params": "{not-json"}, FakeSession(), "q")))
    assert bad["status"] == "error" and "JSON" in bad["error"]

    empty = json.loads(asyncio.run(tool.call({"action": ""}, FakeSession(), "q")))
    assert empty["status"] == "error" and "action" in empty["error"]


def test_tool_toggle_and_stranger_origin():
    plugin, host = _make({"tool_enabled": False})
    r = _tool_call(plugin, "get_group_list")
    assert r["status"] == "denied" and "关闭" in r["error"]
    assert host.api_calls == []

    plugin2, host2 = _make()  # deployment_tier=1, authorized only 10001
    r2 = _tool_call(plugin2, "send_message", {"target_type": "group", "target_id": "1", "message": "x"},
                    session=FakeSession(sender_id="99999"))
    assert r2["status"] == "denied" and host2.sent == []


def test_tool_l2_flow_requires_admin_approval():
    plugin, host = _make({"l2_enabled": True})
    r = _tool_call(plugin, "kick_member", {"group_id": "100", "user_id": "20002"})
    assert r["status"] == "pending_approval"
    assert r["risk_label"] == "破坏性"
    ap_id = r["approval_id"]
    assert host.api_calls == []

    cmd = _cmd(plugin)
    pending_text = _cmd_run(cmd, "pending")
    assert ap_id in pending_text and "kick_member" in pending_text

    # 普通成员不能批准
    assert "管理员" in _cmd_run(cmd, "approve", [ap_id], privilege=1)
    assert plugin.service.approvals[ap_id]["status"] == "pending"

    approved = _cmd_run(cmd, "approve", [ap_id])
    assert "已批准并执行" in approved
    assert host.api_calls == [("bot-1", "kick_member", {"group_id": "100", "user_id": "20002"})]

    # 再批准一次被拒
    again = _cmd_run(cmd, "approve", [ap_id])
    assert "未能执行" in again
    assert len(host.api_calls) == 1

    verify = _cmd_run(cmd, "audit", ["--verify"])
    assert "校验通过" in verify


def test_tool_l2_disabled_by_default():
    plugin, host = _make()
    r = _tool_call(plugin, "kick_member", {"group_id": "100", "user_id": "20002"})
    assert r["status"] == "denied" and "l2_enabled" in r["error"]
    assert host.api_calls == []


# ---------------- command ----------------

def test_command_subcommands_registered():
    cmd = _cmd()
    assert set(cmd.registered_subcommands) == {
        "", "status", "catalog", "pending", "approve", "deny", "audit", "run", "sync-cards", "whoami",
    }
    assert cmd.registered_subcommands["audit"].aliases == ["log"]
    assert cmd.registered_subcommands["catalog"].aliases == ["list", "ls"]


def test_command_requires_admin_everywhere():
    plugin, host = _make()
    cmd = _cmd(plugin)
    for name, args in [
        ("", []), ("status", []), ("catalog", []), ("pending", []),
        ("approve", ["x"]), ("deny", ["x"]), ("audit", []), ("run", ["get_group_list"]), ("whoami", []),
    ]:
        text = _cmd_run(cmd, name, args, privilege=1)
        assert "管理员" in text, name
    assert host.api_calls == []


def test_command_status_catalog_whoami():
    plugin, _ = _make()
    cmd = _cmd(plugin)
    status = _cmd_run(cmd, "status")
    assert "动作风控" in status and "部署档位：T1" in status and "L2 破坏性动作审批：关" in status

    cat = _cmd_run(cmd, "catalog")
    for name in ("get_group_list", "send_message", "kick_member", "leave_group", "now"):
        assert name in cat
    assert "需审批" in cat

    who = _cmd_run(cmd, "whoami", sender="10001")
    assert "10001" in who and "是否在 authorized_qq 中：是" in who
    assert "是否在 authorized_qq 中：否" in _cmd_run(cmd, "whoami", sender="88888")


def test_command_run_executes_read_only_and_validates_json():
    plugin, host = _make()
    cmd = _cmd(plugin)
    ok = _cmd_run(cmd, "run", ["get_group_list"])
    assert "已执行 get_group_list" in ok and "测试群" in ok
    assert host.api_calls[-1][1] == "get_group_list"

    bad = _cmd_run(cmd, "run", ["get_group_info", "{bad json"])
    assert "不是合法 JSON" in bad

    missing = _cmd_run(cmd, "run", ["get_group_info", "{}"])
    assert "未执行" in missing and "group_id" in missing

    no_args = _cmd_run(cmd, "run", [])
    assert "用法" in no_args


def test_command_run_l2_then_deny():
    plugin, host = _make({"l2_enabled": True})
    cmd = _cmd(plugin)
    first = _cmd_run(cmd, "run", ["leave_group", '{"group_id": "100"}'])
    assert "已生成审批单" in first
    assert host.api_calls == []
    ap_id = plugin.service.audit.tail(1)[0]["payload"]["approval_id"]

    denied = _cmd_run(cmd, "deny", [ap_id, "先不退群"])
    assert "已拒绝" in denied
    assert plugin.service.approvals[ap_id]["status"] == "denied"
    assert plugin.service.approvals[ap_id]["reason"] == "先不退群"
    assert host.api_calls == []
    assert "未能执行" in _cmd_run(cmd, "approve", [ap_id])

    bad = _cmd_run(cmd, "deny", ["nonexistent"])
    assert "未能拒绝" in bad


def test_command_audit_tail_and_verify_tamper():
    plugin, _ = _make()
    cmd = _cmd(plugin)
    _cmd_run(cmd, "run", ["get_status"])
    tail = _cmd_run(cmd, "audit", ["5"])
    assert "action.executed" in tail and "get_status" in tail

    assert "校验通过" in _cmd_run(cmd, "audit", ["--verify"])
    # 直接篡改一条记录
    plugin.service.audit.entries[0]["payload"] = '{"tampered": true}'
    broken = _cmd_run(cmd, "audit", ["-v"])
    assert "校验失败" in broken

    assert "用法" in _cmd_run(cmd, "audit", ["abc"])


def test_command_invalid_approve_deny_inputs():
    plugin, _ = _make()
    cmd = _cmd(plugin)
    assert "用法" in _cmd_run(cmd, "approve", [])
    assert "用法" in _cmd_run(cmd, "deny", [])
    assert "未能执行" in _cmd_run(cmd, "approve", ["nope"])
    assert "未能拒绝" in _cmd_run(cmd, "deny", ["nope"])


# ---------------- persistence ----------------

def test_plugin_state_persists_and_reloads_across_instances():
    plugin, host = _make({"l2_enabled": True})
    _tool_call(plugin, "get_group_list")
    r = _tool_call(plugin, "kick_member", {"group_id": "100", "user_id": "20002"})
    ap_id = r["approval_id"]
    assert STATE_KEY in host.storage

    # 新实例读同一份存储（模拟重启）
    host.api_calls.clear()
    plugin2, _ = _make({"l2_enabled": True}, host=host)
    cmd = _cmd(plugin2)
    pending_text = _cmd_run(cmd, "pending")
    assert ap_id in pending_text
    assert "校验通过" in _cmd_run(cmd, "audit", ["--verify"])

    out = _cmd_run(cmd, "approve", [ap_id])
    assert "已批准并执行" in out
    assert host.api_calls == [("bot-1", "kick_member", {"group_id": "100", "user_id": "20002"})]
    assert "校验通过" in _cmd_run(cmd, "audit", ["--verify"])
    # 恢复后的链继续追加，没有断在重启点（2 + 1 + 3 = 6 条）
    assert [e["id"] for e in plugin2.service.audit.entries] == list(range(1, 7))


def test_storage_failure_is_tolerated_not_fatal():
    plugin, host = _make()
    host.fail_storage = True
    r = _tool_call(plugin, "get_group_list")
    assert r["status"] == "executed"
    assert plugin._storage_failed is True


def test_corrupt_state_is_ignored():
    plugin, host = _make()
    host.storage[STATE_KEY] = b"not json at all"
    r = _tool_call(plugin, "get_group_list")
    assert r["status"] == "executed"
    assert len(plugin.service.audit) == 2