"""webguard 插件集成测试：配置解析、工具组件、/webguard 命令。"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import main as webguard_main
from components.commands.webguard import Webguard
from components.tools.fetch import SafeFetchUrl
from main import BigRobotWebguardPlugin

DEFAULT_CFG = {
    "tool_enabled": True,
    "max_chars": 2000,
    "max_bytes": 2_000_000,
    "max_redirects": 3,
    "timeout_s": 15.0,
}


def _make(cfg=None):
    plugin = BigRobotWebguardPlugin()
    plugin._legacy_config = {**DEFAULT_CFG, **(cfg or {})}
    return plugin


def _tool(plugin, params):
    tool = SafeFetchUrl()
    tool.plugin = plugin
    return json.loads(asyncio.run(tool.call(params, SimpleNamespace(), "q")))


def _cmd(plugin):
    cmd = Webguard()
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


def test_sync_config_clamps_bad_values():
    plugin = _make({"max_chars": 999999, "max_bytes": 1, "max_redirects": 99, "timeout_s": "abc"})
    plugin.sync_config()
    assert plugin.max_chars == 6000
    assert plugin.max_bytes == 10_000
    assert plugin.max_redirects == 5
    assert plugin.timeout_s == 15.0

    plugin2 = _make({"max_chars": 10, "timeout_s": 999})
    plugin2.sync_config()
    assert plugin2.max_chars == 200 and plugin2.timeout_s == 30.0


def test_tool_rejects_empty_missing_and_internal_urls_without_network():
    plugin = _make()
    r = _tool(plugin, {})
    assert r["ok"] is False and "url" in r["error"]

    r2 = _tool(plugin, {"url": "http://127.0.0.1:8000/api/config"})
    assert r2["ok"] is False and "内网地址" in r2["error"]

    r3 = _tool(plugin, {"url": "http://169.254.169.254/latest/meta-data/"})
    assert r3["ok"] is False and "元数据" in r3["error"]

    r4 = _tool(plugin, {"url": "file:///etc/passwd"})
    assert r4["ok"] is False and "http/https" in r4["error"]

    tool = SafeFetchUrl()
    tool.plugin = plugin
    assert json.loads(asyncio.run(tool.call({"url": 123}, SimpleNamespace(), "q")))["ok"] is False


def test_tool_disabled_returns_error():
    plugin = _make({"tool_enabled": False})
    r = _tool(plugin, {"url": "https://example.com"})
    assert r["ok"] is False and "关闭" in r["error"]


def test_tool_success_path_uses_plugin_limits(monkeypatch):
    captured = {}

    async def fake_safe_fetch(url, **kw):
        captured["url"] = url
        captured.update(kw)
        return {"ok": True, "url": url, "text": "正文", "chars": 2, "truncated": False, "redirects": 0}

    monkeypatch.setattr(webguard_main, "safe_fetch", fake_safe_fetch)
    plugin = _make({"max_chars": 1500, "max_bytes": 500000, "max_redirects": 2, "timeout_s": 9})
    r = _tool(plugin, {"url": "https://example.com/a"})
    assert r["ok"] is True and r["text"] == "正文"
    assert captured == {
        "url": "https://example.com/a", "max_chars": 1500, "max_bytes": 500000,
        "max_redirects": 2, "timeout_s": 9.0,
    }

    # 工具自带 max_chars 不得超过插件配置上限
    _tool(plugin, {"url": "https://example.com/a", "max_chars": 99999})
    assert captured["max_chars"] == 1500

    # 工具内部异常也返回 JSON，不向管线抛出
    async def boom(*a, **kw):
        raise RuntimeError("kaboom")

    monkeypatch.setattr(webguard_main, "safe_fetch", boom)
    r2 = _tool(plugin, {"url": "https://example.com/a"})
    assert r2["ok"] is False and "kaboom" in r2["error"]


def test_status_and_who_can_use_command():
    plugin = _make()
    cmd = _cmd(plugin)
    assert set(cmd.registered_subcommands) == {"", "fetch"}
    for priv in (0, 1):
        assert "管理员" in _cmd_run(cmd, "", privilege=priv)
        assert "管理员" in _cmd_run(cmd, "fetch", ["https://example.com"], privilege=priv)
    text = _cmd_run(cmd, "")
    assert "网页安全抓取" in text and "2000 字" in text and "3 跳" in text


def test_command_fetch_success_failure_and_usage(monkeypatch):
    async def fake_safe_fetch(url, **kw):
        if "good" in url:
            return {"ok": True, "url": url, "final_url": "https://example.com/good", "status": 200,
                    "title": "好页面", "text": "正" * 1000, "chars": 1000, "redirects": 1, "truncated": True}
        return {"ok": False, "url": url, "error": "页面返回 HTTP 404"}

    monkeypatch.setattr(webguard_main, "safe_fetch", fake_safe_fetch)
    plugin = _make()
    cmd = _cmd(plugin)
    out = _cmd_run(cmd, "fetch", ["https://example.com/good"])
    assert "抓取成功" in out and "好页面" in out and "1 跳" in out and "已截断" in out
    assert "…" in out  # 超过 800 字被截断
    bad = _cmd_run(cmd, "fetch", ["https://example.com/missing"])
    assert "抓取失败" in bad and "404" in bad
    assert "用法" in _cmd_run(cmd, "fetch", [])
    assert "抓取失败" in _cmd_run(cmd, "fetch", ["http://127.0.0.1/"])


def test_command_fetch_returns_non_dict_safely(monkeypatch):
    async def weird(url, **kw):
        return "not-a-dict"

    plugin = _make()
    monkeypatch.setattr(webguard_main, "safe_fetch", weird)
    cmd = _cmd(plugin)
    out = _cmd_run(cmd, "fetch", ["https://example.com"])
    assert "抓取返回异常" in out