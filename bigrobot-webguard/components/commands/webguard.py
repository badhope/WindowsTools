"""/webguard 命令：查看网页抓取护栏状态，或由管理员手动抓取一个 URL 做自检。"""
from __future__ import annotations

import json
from typing import AsyncGenerator

from langbot_plugin.api.definition.components.command.command import Command
from langbot_plugin.api.entities.builtin.command.context import ExecuteContext, CommandReturn

_ADMIN_ONLY = "需要机器人管理员权限（在 BigRobot 的机器人设置里添加管理员）才能使用 /webguard。"


class Webguard(Command):
    def __init__(self):
        super().__init__()

        @self.subcommand(name="", help="查看网页抓取护栏状态", usage="webguard")
        async def root(self, context: ExecuteContext) -> AsyncGenerator[CommandReturn, None]:
            if context.privilege < 2:
                yield CommandReturn(text=_ADMIN_ONLY)
                return
            await self.plugin.ensure_ready()
            yield CommandReturn(text=self.plugin.status_text())

        @self.subcommand(
            name="fetch",
            help="用安全抓取器读一个公网 URL（自检用，返回正文前 800 字）",
            usage="webguard fetch <url>",
            aliases=["f", "test"],
        )
        async def fetch(self, context: ExecuteContext) -> AsyncGenerator[CommandReturn, None]:
            if context.privilege < 2:
                yield CommandReturn(text=_ADMIN_ONLY)
                return
            args = list(context.crt_params or [])
            if not args:
                yield CommandReturn(text="用法：/webguard fetch <url>")
                return
            await self.plugin.ensure_ready()
            raw = await self.plugin.run_fetch(args[0], 800)
            try:
                data = json.loads(raw)
            except Exception:
                data = None
            if not isinstance(data, dict):
                yield CommandReturn(text=f"抓取返回异常：{str(raw)[:300]}")
                return
            if not data.get("ok"):
                yield CommandReturn(text=f"抓取失败：{data.get('error')}")
                return
            lines = [
                f"抓取成功：{data.get('final_url') or data.get('url')}",
                f"HTTP {data.get('status')} | {data.get('chars', 0)} 字 | 重定向 {data.get('redirects', 0)} 跳"
                + (" | 已截断" if data.get("truncated") else ""),
            ]
            if data.get("title"):
                lines.append(f"标题：{data['title']}")
            snippet = str(data.get("text") or "")[:800]
            lines.append(f"正文：{snippet}" + ("…" if len(str(data.get("text") or "")) > 800 else ""))
            yield CommandReturn(text="\n".join(lines))