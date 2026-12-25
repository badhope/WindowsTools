"""/印象 命令：群友管理自己的印象卡，管理员维护群备注与他人的印象。"""
from __future__ import annotations

from typing import AsyncGenerator

from langbot_plugin.api.definition.components.command.command import Command
from langbot_plugin.api.entities.builtin.command.context import ExecuteContext, CommandReturn

from main import _session_identity

_ADMIN_ONLY = "这个只有机器人管理员能用。"
_HELP = (
    "用法：\n"
    "• /印象 —— 看自己的印象卡\n"
    "• /印象 加 <一句> —— 记一条自己的长期偏好/特点，如 /印象 加 喜欢喝美式\n"
    "• /印象 外号 <外号> —— 让大嘴鱼记住你的外号\n"
    "• /印象 删 <序号> —— 删掉自己的一条印象\n"
    "• /印象 清空 —— 清空自己的印象和外号\n"
    "• /印象 群 —— 看本群备注\n"
    "管理员：/印象 名单、/印象 给 <QQ或群昵称> <内容>、/印象 群加 <内容>、/印象 群删 <序号>、/印象 忘 <QQ或群昵称>"
)


def _join_tail(args: list[str], start: int = 0) -> str:
    return " ".join(str(a).strip() for a in args[start:] if str(a).strip()).strip()


class Impression(Command):
    def __init__(self):
        super().__init__()

        @self.subcommand(name="", help="看自己的印象卡与用法", usage="印象")
        async def root(self, context: ExecuteContext) -> AsyncGenerator[CommandReturn, None]:
            await self.plugin.ensure_ready()
            scope, uid, _ = _session_identity(getattr(context, "session", None))
            if not uid:
                yield CommandReturn(text="拿不到当前会话身份，发不了印象卡。")
                return
            yield CommandReturn(text=self.plugin.store.format_self(scope, uid) + "\n\n" + _HELP)

        @self.subcommand(name="看", help="看自己的印象卡", usage="印象 看")
        async def show(self, context: ExecuteContext) -> AsyncGenerator[CommandReturn, None]:
            await self.plugin.ensure_ready()
            scope, uid, _ = _session_identity(getattr(context, "session", None))
            yield CommandReturn(text=self.plugin.store.format_self(scope, uid))

        @self.subcommand(name="加", help="记一条自己的长期印象", usage="印象 加 <内容>")
        async def add(self, context: ExecuteContext) -> AsyncGenerator[CommandReturn, None]:
            await self.plugin.ensure_ready()
            scope, uid, _ = _session_identity(getattr(context, "session", None))
            note = _join_tail(list(context.crt_params or []))
            if not note:
                yield CommandReturn(text="用法：/印象 加 <一句，比如：喜欢喝美式>")
                return
            ok, msg = await self.plugin.add_self_note(scope, uid, note)
            if ok:
                yield CommandReturn(text=f"记下了：{msg}。以后别自己装不认识啊。")
            else:
                yield CommandReturn(text=f"没记上：{msg}")

        @self.subcommand(name="外号", help="记一个自己的外号", usage="印象 外号 <外号>")
        async def alias(self, context: ExecuteContext) -> AsyncGenerator[CommandReturn, None]:
            await self.plugin.ensure_ready()
            scope, uid, _ = _session_identity(getattr(context, "session", None))
            text = _join_tail(list(context.crt_params or []))
            if not text:
                yield CommandReturn(text="用法：/印象 外号 <外号>")
                return
            ok, msg = await self.plugin.add_self_alias(scope, uid, text)
            if ok:
                yield CommandReturn(text=f"行，外号记下了：{msg}。")
            else:
                yield CommandReturn(text=f"没记上：{msg}")

        @self.subcommand(name="删", help="按序号删掉自己的一条印象", usage="印象 删 <序号>")
        async def delete(self, context: ExecuteContext) -> AsyncGenerator[CommandReturn, None]:
            await self.plugin.ensure_ready()
            scope, uid, _ = _session_identity(getattr(context, "session", None))
            args = list(context.crt_params or [])
            if not args:
                yield CommandReturn(text="用法：/印象 删 <序号>（序号看 /印象）")
                return
            try:
                idx = int(str(args[0]).strip())
            except ValueError:
                yield CommandReturn(text="序号得是数字，比如 /印象 删 1")
                return
            ok, msg = await self.plugin.remove_self_note(scope, uid, idx)
            yield CommandReturn(text=(f"删掉了第 {idx} 条：{msg}" if ok else f"没删成：{msg}"))

        @self.subcommand(name="清空", help="清空自己的印象和外号", usage="印象 清空")
        async def clear(self, context: ExecuteContext) -> AsyncGenerator[CommandReturn, None]:
            await self.plugin.ensure_ready()
            scope, uid, _ = _session_identity(getattr(context, "session", None))
            ok = await self.plugin.clear_self(scope, uid)
            yield CommandReturn(text=("你自己的印象和外号都清空了。" if ok else "你还没记过印象。"))

        @self.subcommand(name="群", help="查看本群备注", usage="印象 群")
        async def group_info(self, context: ExecuteContext) -> AsyncGenerator[CommandReturn, None]:
            await self.plugin.ensure_ready()
            scope, uid, is_group = _session_identity(getattr(context, "session", None))
            if not is_group:
                yield CommandReturn(text="私聊里没有群备注，回群里用 /印象 群。")
                return
            s = self.plugin.store
            g = s.groups.get(scope) or {}
            lines = [f"本群：{g.get('name') or scope}"]
            notes = g.get("notes") or []
            if notes:
                lines.append("群备注：")
                for i, n in enumerate(notes, 1):
                    lines.append(f"{i}. {n}")
            else:
                lines.append("群备注：还没记。")
            yield CommandReturn(text="\n".join(lines))

        @self.subcommand(name="名单", help="管理员：列出本群有印象的群友", usage="印象 名单")
        async def member_list(self, context: ExecuteContext) -> AsyncGenerator[CommandReturn, None]:
            if context.privilege < 2:
                yield CommandReturn(text=_ADMIN_ONLY)
                return
            await self.plugin.ensure_ready()
            scope, uid, is_group = _session_identity(getattr(context, "session", None))
            if not is_group:
                yield CommandReturn(text="名单只能在群里看。")
                return
            yield CommandReturn(text=self.plugin.store.format_member_list(scope))

        @self.subcommand(name="给", help="管理员：给别人记一条印象", usage="印象 给 <QQ或群昵称> <内容>")
        async def admin_add(self, context: ExecuteContext) -> AsyncGenerator[CommandReturn, None]:
            if context.privilege < 2:
                yield CommandReturn(text=_ADMIN_ONLY)
                return
            await self.plugin.ensure_ready()
            scope, uid, is_group = _session_identity(getattr(context, "session", None))
            args = list(context.crt_params or [])
            if not is_group or len(args) < 2:
                yield CommandReturn(text="用法：/印象 给 <QQ号或完整群昵称> <内容>")
                return
            target, note = str(args[0]), _join_tail(args, 1)
            ok, msg = await self.plugin.admin_add_peer_note(scope, target, note)
            yield CommandReturn(text=(f"给 {target} 记下了：{msg}" if ok else f"没记上：{msg}"))

        @self.subcommand(name="群加", help="管理员：给本群加一条群备注", usage="印象 群加 <内容>")
        async def group_add(self, context: ExecuteContext) -> AsyncGenerator[CommandReturn, None]:
            if context.privilege < 2:
                yield CommandReturn(text=_ADMIN_ONLY)
                return
            await self.plugin.ensure_ready()
            scope, uid, is_group = _session_identity(getattr(context, "session", None))
            note = _join_tail(list(context.crt_params or []))
            if not is_group or not note:
                yield CommandReturn(text="在群里用：/印象 群加 <内容，比如：这个群爱聊数码和球赛>")
                return
            ok, msg = self.plugin.store.add_group_note(scope, note)
            if ok:
                await self.plugin.persist(force=True)
                yield CommandReturn(text=f"群备注记下了：{msg}")
            else:
                yield CommandReturn(text=f"没记上：{msg}")

        @self.subcommand(name="群删", help="管理员：按序号删群备注", usage="印象 群删 <序号>")
        async def group_delete(self, context: ExecuteContext) -> AsyncGenerator[CommandReturn, None]:
            if context.privilege < 2:
                yield CommandReturn(text=_ADMIN_ONLY)
                return
            await self.plugin.ensure_ready()
            scope, uid, is_group = _session_identity(getattr(context, "session", None))
            args = list(context.crt_params or [])
            if not is_group or not args:
                yield CommandReturn(text="用法：/印象 群删 <序号>（序号用 /印象 群 看）")
                return
            try:
                idx = int(str(args[0]).strip())
            except ValueError:
                yield CommandReturn(text="序号得是数字，比如 /印象 群删 1")
                return
            ok, msg = self.plugin.store.remove_group_note(scope, idx)
            if ok:
                await self.plugin.persist(force=True)
                yield CommandReturn(text=f"删掉了第 {idx} 条群备注：{msg}")
            else:
                yield CommandReturn(text=f"没删成：{msg}")

        @self.subcommand(name="忘", help="管理员：删掉某位群友的印象卡", usage="印象 忘 <QQ或群昵称>")
        async def admin_forget(self, context: ExecuteContext) -> AsyncGenerator[CommandReturn, None]:
            if context.privilege < 2:
                yield CommandReturn(text=_ADMIN_ONLY)
                return
            await self.plugin.ensure_ready()
            scope, uid, is_group = _session_identity(getattr(context, "session", None))
            target = _join_tail(list(context.crt_params or []))
            if not is_group or not target:
                yield CommandReturn(text="用法：/印象 忘 <QQ号或完整群昵称>")
                return
            ok = await self.plugin.admin_forget(scope, target)
            yield CommandReturn(text=(f"已经把 {target} 的印象卡删了。" if ok else f"本群没找到「{target}」。"))

        @self.subcommand(name="帮助", help="查看用法", usage="印象 帮助")
        async def help_cmd(self, context: ExecuteContext) -> AsyncGenerator[CommandReturn, None]:
            yield CommandReturn(text=_HELP)