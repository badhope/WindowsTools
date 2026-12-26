"""群名片同步：机器人挑选、返回兼容、逐群设置与失败隔离。"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

from bigrobot_actions_core.group_card import (
    extract_login_user_id,
    normalize_group_ids,
    pick_qq_bot,
    response_ok,
    sync_group_cards,
)
from components.commands.actions import Actions
from main import BigRobotActionsPlugin


def test_pick_qq_bot_prefers_aiocqhttp():
    bots = [
        {"uuid": "http-1", "adapter": "http_bot", "enable": True},
        {"uuid": "qq-1", "adapter": "aiocqhttp", "enable": True},
    ]
    assert pick_qq_bot(bots) == "qq-1"
    assert pick_qq_bot(bots, preferred="http-1") == "qq-1"
    assert pick_qq_bot(bots, preferred="qq-1") == "qq-1"
    assert pick_qq_bot([{"uuid": "http-1", "adapter": "http_bot"}]) == ""


def test_normalize_groups_handles_all_shapes():
    assert normalize_group_ids([{"id": 1, "name": "a"}, {"group_id": "2"}, {"id": "1"}]) == ["1", "2"]
    assert normalize_group_ids({"groups": [{"group_id": 3}]}) == ["3"]
    assert normalize_group_ids([SimpleNamespace(id=4), SimpleNamespace(group_id="5")]) == ["4", "5"]
    assert normalize_group_ids({"data": [{"group_id": 6}]}) == ["6"]
    assert normalize_group_ids(None) == []
    assert normalize_group_ids(SimpleNamespace(groups=[{"group_id": 7}])) == ["7"]


def test_login_and_response_helpers():
    assert extract_login_user_id({"retcode": 0, "data": {"user_id": 3876137118}}) == "3876137118"
    assert extract_login_user_id({"user_id": "42"}) == "42"
    assert extract_login_user_id({"data": {"data": {"user_id": 7}}}) == "7"
    assert extract_login_user_id({}) == ""
    assert response_ok({"retcode": 0, "status": "ok"}) == (True, "")
    assert response_ok({"retcode": 100})[0] is False
    assert response_ok({"status": "failed", "message": "not in group"})[0] is False
    assert response_ok({"error": "boom"}) == (False, "boom")


def test_sync_group_cards_sets_every_group_and_isolates_failures():
    calls = []

    async def api(bot_uuid, action, params):
        calls.append((bot_uuid, action, params))
        if action == "get_group_list":
            return [{"id": 100, "name": "甲"}, {"id": 200, "name": "乙"}]
        if action == "call_platform_api" and params["action"] == "get_login_info":
            return {"retcode": 0, "data": {"user_id": 3876137118}}
        if action == "call_platform_api" and params["params"]["group_id"] == 200:
            raise RuntimeError("群 200 权限不足")
        return {"retcode": 0}

    bots = [{"uuid": "http", "adapter": "http_bot"}, {"uuid": "qq", "adapter": "aiocqhttp", "enable": True}]
    res = asyncio.run(sync_group_cards(api, bots, "大嘴鱼"))
    assert res["total"] == 2 and res["ok"] == 1 and res["failed"] == 1
    assert res["failures"] == [{"group_id": "200", "error": "群 200 权限不足"}]
    card_calls = [c for c in calls if c[1] == "call_platform_api" and c[2]["action"] == "set_group_card"]
    assert card_calls[0][0] == "qq"
    assert card_calls[0][2]["params"] == {"group_id": 100, "user_id": 3876137118, "card": "大嘴鱼"}


class _Host:
    def __init__(self):
        self.storage = {}
        self.sync_calls = []

    def attach(self, plugin):
        host = self

        async def get_plugin_storage(key):
            return host.storage.get(key)

        async def set_plugin_storage(key, value):
            host.storage[key] = value

        async def get_bots():
            return [
                {"uuid": "http-1", "adapter": "http_bot", "enable": True},
                {"uuid": "qq-1", "adapter": "aiocqhttp", "enable": True},
            ]

        async def call_platform_api(bot_uuid, action, params):
            host.sync_calls.append((bot_uuid, action, params))
            if action == "get_group_list":
                return [{"id": 539621291, "name": "测试群"}]
            if action == "call_platform_api" and params["action"] == "get_login_info":
                return {"data": {"user_id": 3876137118}}
            return {"retcode": 0}

        async def send_message(*args, **kwargs):
            return {}

        plugin.get_plugin_storage = get_plugin_storage
        plugin.set_plugin_storage = set_plugin_storage
        plugin.get_bots = get_bots
        plugin.call_platform_api = call_platform_api
        plugin.send_message = send_message


def _plugin():
    plugin = BigRobotActionsPlugin()
    host = _Host()
    plugin._legacy_config = {"auto_sync_group_card": True, "group_card_name": "大嘴鱼"}
    host.attach(plugin)
    return plugin, host


def test_plugin_sync_and_admin_command():
    plugin, host = _plugin()
    res = asyncio.run(plugin.sync_group_cards())
    assert res["ok"] == 1 and res["failed"] == 0
    assert plugin._card_sync_done() is True
    assert "群名片同步：大嘴鱼" in plugin.status_text()

    cmd = Actions()
    cmd.plugin = plugin
    ctx = SimpleNamespace(privilege=2, crt_params=[], sender_id="10001", session=None)

    async def run():
        out = []
        async for item in cmd.registered_subcommands["sync-cards"].subcommand(cmd, ctx):
            out.append(item.text)
        return "".join(out)

    text = asyncio.run(run())
    assert "成功 1" in text
    ctx2 = SimpleNamespace(privilege=0, crt_params=[], sender_id="999", session=None)

    async def run_denied():
        out = []
        async for item in cmd.registered_subcommands["sync-cards"].subcommand(cmd, ctx2):
            out.append(item.text)
        return "".join(out)

    assert "管理员" in asyncio.run(run_denied())

def test_maybe_auto_sync_skips_when_done_and_handles_no_scope_failure():
    plugin, host = _plugin()

    # 未同步时触发一次；成功后再次触发不会重复
    res = asyncio.run(plugin.maybe_auto_sync_group_cards())
    assert res and res["ok"] == 1
    n_before = len(host.sync_calls)
    assert asyncio.run(plugin.maybe_auto_sync_group_cards()) is None
    assert len(host.sync_calls) == n_before

    # 关闭开关时不触发
    plugin.auto_sync_group_card = False
    plugin._card_sync_state = {}
    assert asyncio.run(plugin.maybe_auto_sync_group_cards()) is None
    assert len(host.sync_calls) == n_before


def test_partial_group_card_failure_does_not_retry_every_message():
    """有群因权限改不了名片时，不能每条消息都全量重试 set_group_card。"""
    plugin, host = _plugin()
    plugin._state_loaded = True
    plugin._card_sync_state = {
        "card": "大嘴鱼",
        "total": 33,
        "ok": 32,
        "failed": 1,
        "at": 1234567890,
    }
    assert plugin._card_sync_done() is True
    assert asyncio.run(plugin.maybe_auto_sync_group_cards()) is None
    assert host.sync_calls == []
