"""Tests for on-demand group history formatting and new defaults."""
from __future__ import annotations

import asyncio
import json

from bigrobot_relations_core.history import format_history_messages
from main import BigRobotRelationsPlugin


def _msg(uid, name, text, ts=1798284000):
    return {
        "user_id": uid,
        "time": ts,
        "sender": {"card": "", "nickname": name},
        "message": [{"type": "text", "data": {"text": text}}],
    }


def test_format_history_keeps_order_and_filters_bots_and_secrets():
    ts = 1798284000
    msgs = [
        _msg("2001", "阿城", "第一条", ts),
        _msg("3876137118", "大嘴鱼", "我自己说的", ts + 1),
        _msg("2002", "小李", "密码是 abc123", ts + 2),
        {
            "user_id": "2003",
            "time": ts + 3,
            "sender": {"card": "群名片", "nickname": "路人"},
            "message": [
                {"type": "at", "data": {"qq": "3876137118"}},
                {"type": "image", "data": {"url": "http://x"}},
                {"type": "text", "data": {"text": "看图"}},
            ],
        },
        _msg("2004", "老王", "最后一条", ts + 4),
    ]
    lines = format_history_messages(msgs, {"3876137118"}, limit=100)
    assert len(lines) == 3
    assert "第一条" in lines[0]
    assert "群名片：[图片] 看图" in lines[1]
    assert "最后一条" in lines[2]
    assert all("密码" not in x for x in lines)


def test_format_history_keeps_newest_when_over_char_budget():
    msgs = [_msg(str(2000 + i), f"人{i}", f"第{i}条" + "内容" * 10) for i in range(10)]
    lines = format_history_messages(msgs, set(), limit=100, max_total_chars=80)
    assert lines
    assert "第9条" in lines[-1]
    assert sum(len(x) + 1 for x in lines) <= 90


def test_new_defaults_30_recent_and_100_history(plugin, monkeypatch):
    plugin.sync_config()
    assert plugin.recent_context_max_messages == 30
    assert plugin.history_fetch_max_messages == 100
    assert plugin.history_fetch_enabled is True
    monkeypatch.setattr(plugin, "get_config", lambda: {
        "recent_context_max_messages": 999,
        "history_fetch_max_messages": 999,
    })
    plugin.sync_config()
    assert plugin.recent_context_max_messages == 30
    assert plugin.history_fetch_max_messages == 100
    monkeypatch.setattr(plugin, "get_config", lambda: {
        "recent_context_max_messages": 12,
        "history_fetch_max_messages": 5,
    })
    plugin.sync_config()
    assert plugin.recent_context_max_messages == 12
    assert plugin.history_fetch_max_messages == 5


def test_fetch_history_tool_clamps_and_reports(plugin, monkeypatch):
    def fake_fetch(group_id, count):
        return {"ok": True, "group_id": group_id, "count": 1, "messages": "12:00 阿城：你好"}

    monkeypatch.setattr(plugin, "_fetch_group_history_sync", fake_fetch)
    out = json.loads(asyncio.run(plugin.fetch_group_history_tool("539621291", 999)))
    assert out["ok"] is True
    assert out["count"] == 1
    out2 = json.loads(asyncio.run(plugin.fetch_group_history_tool("person_1", 100)))
    assert out2["ok"] is False
def test_history_filters_other_bots_and_dangerous_commands():
    msgs = [
        {"user_id": 2001, "time": 1700000001, "sender": {"nickname": "小阿斯特拉哦 [机器人]"}, "message": [{"type": "text", "data": {"text": "bot reply"}}]},
        {"user_id": 2002, "time": 1700000002, "sender": {"nickname": "阿城"}, "message": [{"type": "text", "data": {"text": "rm -rf /path/{*,.*}"}}]},
        {"user_id": 2003, "time": 1700000003, "sender": {"nickname": "小李"}, "message": [{"type": "text", "data": {"text": "正常聊天"}}]},
    ]
    lines = format_history_messages(msgs, {"3876137118"}, limit=100)
    assert lines == ["00:00 小李：正常聊天"] or any("正常聊天" in x for x in lines)
    assert all("rm -rf" not in x and "小阿斯特拉" not in x for x in lines)
