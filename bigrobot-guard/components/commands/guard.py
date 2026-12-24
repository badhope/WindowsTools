"""/guard 命令：查看护栏状态、解除静默、重置节流统计（仅机器人管理员）。"""
from __future__ import annotations

from typing import AsyncGenerator

from langbot_plugin.api.definition.components.command.command import Command
from langbot_plugin.api.entities.builtin.command.context import ExecuteContext, CommandReturn

_ADMIN_ONLY = "需要机器人管理员权限（在 BigRobot 的机器人设置里添加管理员）才能使用 /guard。"


class Guard(Command):
    def __init__(self):
        super().__init__()

        @self.subcommand(
            name="",
            help="查看群聊护栏状态",
            usage="guard",
        )
        async def root(self, context: ExecuteContext) -> AsyncGenerator[CommandReturn, None]:
            if context.privilege < 2:
                yield CommandReturn(text=_ADMIN_ONLY)
                return
            yield CommandReturn(text=self.plugin.status_text())

        @self.subcommand(
            name="status",
            help="查看群聊护栏状态",
            usage="guard status",
            aliases=["s"],
        )
        async def status(self, context: ExecuteContext) -> AsyncGenerator[CommandReturn, None]:
            if context.privilege < 2:
                yield CommandReturn(text=_ADMIN_ONLY)
                return
            yield CommandReturn(text=self.plugin.status_text())

        @self.subcommand(
            name="unmute",
            help="解除某个成员（或 all）的循环护栏静默",
            usage="guard unmute <对方ID|all>",
            aliases=["u"],
        )
        async def unmute(self, context: ExecuteContext) -> AsyncGenerator[CommandReturn, None]:
            if context.privilege < 2:
                yield CommandReturn(text=_ADMIN_ONLY)
                return
            args = list(context.crt_params or [])
            if not args:
                yield CommandReturn(text="用法：/guard unmute <对方ID|all>")
                return
            target = args[0]
            count = self.plugin.unmute_peer(target)
            await self.plugin.persist(force=True)
            if count:
                yield CommandReturn(text=f"已解除 {count} 个静默（{target}）。")
            else:
                yield CommandReturn(text=f"没有找到 {target} 的静默记录。")

        @self.subcommand(
            name="reset",
            help="清空拟人节流计数与统计（不清静默表）",
            usage="guard reset",
            aliases=["r"],
        )
        async def reset(self, context: ExecuteContext) -> AsyncGenerator[CommandReturn, None]:
            if context.privilege < 2:
                yield CommandReturn(text=_ADMIN_ONLY)
                return
            self.plugin.reset_throttle()
            await self.plugin.persist(force=True)
            yield CommandReturn(text="已清空节流计数与统计（静默表保留，可用 /guard unmute all 清）。")