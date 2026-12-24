"""/persona 命令：查看角色卡、切换角色（全局 / 仅本会话）、体检一段文本、查看统计与能力边界（仅机器人管理员）。"""
from __future__ import annotations

from typing import AsyncGenerator

from langbot_plugin.api.definition.components.command.command import Command
from langbot_plugin.api.entities.builtin.command.context import ExecuteContext, CommandReturn

from main import session_key

_ADMIN_ONLY = "需要机器人管理员权限（在 BigRobot 的机器人设置里添加管理员）才能使用 /persona。"
_HERE_WORDS = {"here", "本群", "当前", "这个会话"}


def _ctx_session_key(context: ExecuteContext) -> str:
    sess = getattr(context, "session", None)
    if sess is None:
        return ""
    return session_key(getattr(sess, "launcher_type", ""), getattr(sess, "launcher_id", ""))


class Persona(Command):
    def __init__(self):
        super().__init__()

        @self.subcommand(name="", help="查看角色人设与质量闸门状态", usage="persona")
        async def root(self, context: ExecuteContext) -> AsyncGenerator[CommandReturn, None]:
            if context.privilege < 2:
                yield CommandReturn(text=_ADMIN_ONLY)
                return
            await self.plugin.ensure_ready()
            yield CommandReturn(text=self.plugin.status_text())

        @self.subcommand(name="status", help="查看角色人设与质量闸门状态", usage="persona status", aliases=["s"])
        async def status(self, context: ExecuteContext) -> AsyncGenerator[CommandReturn, None]:
            if context.privilege < 2:
                yield CommandReturn(text=_ADMIN_ONLY)
                return
            await self.plugin.ensure_ready()
            yield CommandReturn(text=self.plugin.status_text())

        @self.subcommand(name="list", help="列出全部可用角色卡", usage="persona list", aliases=["ls"])
        async def list_cmd(self, context: ExecuteContext) -> AsyncGenerator[CommandReturn, None]:
            if context.privilege < 2:
                yield CommandReturn(text=_ADMIN_ONLY)
                return
            await self.plugin.ensure_ready()
            yield CommandReturn(text=self.plugin.format_list())

        @self.subcommand(name="show", help="查看某张角色卡的结构与预览", usage="persona show <id>")
        async def show(self, context: ExecuteContext) -> AsyncGenerator[CommandReturn, None]:
            if context.privilege < 2:
                yield CommandReturn(text=_ADMIN_ONLY)
                return
            await self.plugin.ensure_ready()
            args = list(context.crt_params or [])
            pid = args[0] if args else self.plugin.current_persona_id()
            if not pid:
                yield CommandReturn(text="用法：/persona show <id>（用 /persona list 查看可用 id）")
                return
            yield CommandReturn(text=self.plugin.format_persona(pid))

        @self.subcommand(
            name="use",
            help="切换到某张角色卡（加 here 只对当前会话生效）",
            usage="persona use <id> [here]",
            aliases=["u"],
        )
        async def use(self, context: ExecuteContext) -> AsyncGenerator[CommandReturn, None]:
            if context.privilege < 2:
                yield CommandReturn(text=_ADMIN_ONLY)
                return
            await self.plugin.ensure_ready()
            args = list(context.crt_params or [])
            if not args:
                yield CommandReturn(text="用法：/persona use <id> [here]（用 /persona list 查看可用 id）")
                return
            pid = args[0]
            if pid not in self.plugin.cards:
                yield CommandReturn(text=f"没有这个角色：{pid}。用 /persona list 查看可用 id。")
                return
            card = self.plugin.cards[pid]
            if len(args) > 1 and args[1].lower() in _HERE_WORDS:
                skey = _ctx_session_key(context)
                if not skey:
                    yield CommandReturn(text="拿不到当前会话标识，无法只对本会话切换；可用 /persona use <id> 全局切换。")
                    return
                self.plugin.set_chat_persona(skey, pid)
                await self.plugin.persist(force=True)
                yield CommandReturn(text=f"本会话已切换到「{card.name}」（{pid}），其它会话不受影响。")
                return
            self.plugin.set_global_persona(pid)
            await self.plugin.persist(force=True)
            yield CommandReturn(text=f"已全局切换到「{card.name}」（{pid}）。发送 /persona use {pid} here 可只改当前会话。")

        @self.subcommand(name="off", help="关闭人设注入（保留质量闸门）", usage="persona off")
        async def off(self, context: ExecuteContext) -> AsyncGenerator[CommandReturn, None]:
            if context.privilege < 2:
                yield CommandReturn(text=_ADMIN_ONLY)
                return
            await self.plugin.ensure_ready()
            self.plugin.set_global_persona("")
            await self.plugin.persist(force=True)
            yield CommandReturn(text="已关闭人设注入（当前角色设为空）。用 /persona on 或 /persona use <id> 重新启用。")

        @self.subcommand(name="on", help="恢复使用默认角色", usage="persona on")
        async def on(self, context: ExecuteContext) -> AsyncGenerator[CommandReturn, None]:
            if context.privilege < 2:
                yield CommandReturn(text=_ADMIN_ONLY)
                return
            await self.plugin.ensure_ready()
            pid = self.plugin.default_persona
            self.plugin.set_global_persona(pid)
            await self.plugin.persist(force=True)
            card = self.plugin.cards.get(pid)
            name = card.name if card else pid
            yield CommandReturn(text=f"已启用默认角色「{name}」（{pid}）。")

        @self.subcommand(
            name="clear",
            help="清除本会话的角色覆盖（加 global 则恢复默认角色）",
            usage="persona clear [global]",
            aliases=["reset"],
        )
        async def clear(self, context: ExecuteContext) -> AsyncGenerator[CommandReturn, None]:
            if context.privilege < 2:
                yield CommandReturn(text=_ADMIN_ONLY)
                return
            await self.plugin.ensure_ready()
            args = list(context.crt_params or [])
            if args and args[0].lower() in ("global", "全局"):
                self.plugin.set_global_persona(None)
                await self.plugin.persist(force=True)
                yield CommandReturn(text=f"已恢复默认角色（{self.plugin.default_persona}）。")
                return
            skey = _ctx_session_key(context)
            if skey and skey in self.plugin.chat_overrides:
                self.plugin.set_chat_persona(skey, None)
                await self.plugin.persist(force=True)
                yield CommandReturn(text="已清除本会话的角色覆盖，回到全局角色。")
            else:
                yield CommandReturn(text="本会话没有单独设置角色覆盖。")

        @self.subcommand(
            name="check",
            help="用规则体检一段回复文本",
            usage="persona check <一段回复文本>",
            aliases=["c"],
        )
        async def check(self, context: ExecuteContext) -> AsyncGenerator[CommandReturn, None]:
            if context.privilege < 2:
                yield CommandReturn(text=_ADMIN_ONLY)
                return
            await self.plugin.ensure_ready()
            args = list(context.crt_params or [])
            if not args:
                yield CommandReturn(text="用法：/persona check <一段回复文本>")
                return
            skey = _ctx_session_key(context) or None
            yield CommandReturn(text=self.plugin.check_text(" ".join(args), skey))

        @self.subcommand(name="stats", help="查看质量闸门统计与最近体检记录", usage="persona stats")
        async def stats(self, context: ExecuteContext) -> AsyncGenerator[CommandReturn, None]:
            if context.privilege < 2:
                yield CommandReturn(text=_ADMIN_ONLY)
                return
            await self.plugin.ensure_ready()
            yield CommandReturn(text=self.plugin.status_text())

        @self.subcommand(
            name="reset-stats",
            help="清空统计与最近体检记录（不清角色设置）",
            usage="persona reset-stats",
            aliases=["resetstats"],
        )
        async def reset_stats(self, context: ExecuteContext) -> AsyncGenerator[CommandReturn, None]:
            if context.privilege < 2:
                yield CommandReturn(text=_ADMIN_ONLY)
                return
            await self.plugin.ensure_ready()
            self.plugin.reset_stats()
            await self.plugin.persist(force=True)
            yield CommandReturn(text="已清空质量闸门统计与最近体检记录。")

        @self.subcommand(
            name="caps",
            help="查看某角色的能力边界（声明式白名单）",
            usage="persona caps [id]",
        )
        async def caps(self, context: ExecuteContext) -> AsyncGenerator[CommandReturn, None]:
            if context.privilege < 2:
                yield CommandReturn(text=_ADMIN_ONLY)
                return
            await self.plugin.ensure_ready()
            args = list(context.crt_params or [])
            skey = _ctx_session_key(context) or None
            pid = args[0] if args else self.plugin.current_persona_id(skey)
            yield CommandReturn(text=self.plugin.format_caps(pid or ""))
