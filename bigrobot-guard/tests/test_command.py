"""/guard 命令单测。"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

from components.commands.guard import Guard


class FakePlugin:
    def __init__(self):
        self.unmute_calls = []
        self.reset_calls = 0
        self.persist_calls = []

    def status_text(self):
        return "STATUS-OK"

    def unmute_peer(self, target):
        self.unmute_calls.append(target)
        return 1 if target in ("20002", "all") else 0

    def reset_throttle(self):
        self.reset_calls += 1

    async def persist(self, *, force=False):
        self.persist_calls.append(force)


def _run(cmd: Guard, name: str, privilege: int = 2, args: list[str] | None = None):
    async def collect():
        gen = cmd.registered_subcommands[name].subcommand(
            cmd, SimpleNamespace(privilege=privilege, crt_params=args or [])
        )
        out = []
        async for ret in gen:
            out.append(ret.text)
        return "".join(out)

    return asyncio.run(collect())


def _make():
    cmd = Guard()
    cmd.plugin = FakePlugin()
    return cmd


def test_subcommands_registered():
    cmd = _make()
    assert set(cmd.registered_subcommands) == {"", "status", "unmute", "reset"}
    assert cmd.registered_subcommands["status"].aliases == ["s"]
    assert cmd.registered_subcommands["unmute"].aliases == ["u"]
    assert cmd.registered_subcommands["reset"].aliases == ["r"]


def test_status_requires_admin():
    cmd = _make()
    for priv in (0, 1):
        text = _run(cmd, "status", privilege=priv)
        assert "管理员" in text
        assert "STATUS-OK" not in text
    assert _run(cmd, "status", privilege=2) == "STATUS-OK"
    assert _run(cmd, "", privilege=2) == "STATUS-OK"


def test_unmute_target_and_all():
    cmd = _make()
    assert "用法" in _run(cmd, "unmute", args=[])
    assert "已解除 1" in _run(cmd, "unmute", args=["20002"])
    assert "没有找到" in _run(cmd, "unmute", args=["99999"])
    assert cmd.plugin.unmute_calls == ["20002", "99999"]
    assert cmd.plugin.persist_calls == [True, True]


def test_unmute_requires_admin():
    cmd = _make()
    text = _run(cmd, "unmute", privilege=1, args=["20002"])
    assert "管理员" in text
    assert cmd.plugin.unmute_calls == []


def test_reset_calls_plugin():
    cmd = _make()
    text = _run(cmd, "reset", privilege=2)
    assert "已清空" in text
    assert cmd.plugin.reset_calls == 1
    assert cmd.plugin.persist_calls == [True]