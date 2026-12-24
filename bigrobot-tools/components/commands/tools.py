"""/tools 命令：查看日常工具箱状态。"""
from __future__ import annotations

from typing import AsyncGenerator

from langbot_plugin.api.definition.components.command.command import Command
from langbot_plugin.api.entities.builtin.command.context import ExecuteContext, CommandReturn


class ToolsCommand(Command):
    def __init__(self):
        super().__init__()

        @self.subcommand(name="", help="查看日常工具箱状态", usage="tools")
        async def root(self, context: ExecuteContext) -> AsyncGenerator[CommandReturn, None]:
            await self.plugin.ensure_ready()
            yield CommandReturn(text=self.plugin.status_text())
