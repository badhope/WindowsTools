"""/actions 命令：查看风控状态、动作目录、待审批单、批准/拒绝、审计校验、手动发起动作。

全部子命令限机器人管理员（privilege >= 2）。L2 动作即使在命令行发起也必须先建审批单，
再用另一条 `/actions approve <id>` 才会执行。
"""
from __future__ import annotations

import json
from typing import AsyncGenerator

from langbot_plugin.api.definition.components.command.command import Command
from langbot_plugin.api.entities.builtin.command.context import ExecuteContext, CommandReturn

_ADMIN_ONLY = "需要机器人管理员权限（在 BigRobot 的机器人设置里添加管理员）才能使用 /actions。"


def _session_bot_uuid(context) -> str:
    session = getattr(context, "session", None)
    return str(getattr(session, "bot_uuid", "") or "") if session is not None else ""


def _principal(context):
    """延迟导入避免命令模块在无插件包路径时导入失败。"""
    from main import principal_from_context

    return principal_from_context(context)


class Actions(Command):
    def __init__(self):
        super().__init__()

        @self.subcommand(name="", help="查看动作风控状态", usage="actions")
        async def root(self, context: ExecuteContext) -> AsyncGenerator[CommandReturn, None]:
            if context.privilege < 2:
                yield CommandReturn(text=_ADMIN_ONLY)
                return
            plugin = self.plugin
            await plugin.ensure_ready()
            yield CommandReturn(text=plugin.status_text())

        @self.subcommand(name="status", help="查看动作风控状态", usage="actions status", aliases=["s"])
        async def status(self, context: ExecuteContext) -> AsyncGenerator[CommandReturn, None]:
            if context.privilege < 2:
                yield CommandReturn(text=_ADMIN_ONLY)
                return
            await self.plugin.ensure_ready()
            yield CommandReturn(text=self.plugin.status_text())

        @self.subcommand(name="catalog", help="列出全部动作及风险等级", usage="actions catalog", aliases=["list", "ls"])
        async def catalog_cmd(self, context: ExecuteContext) -> AsyncGenerator[CommandReturn, None]:
            if context.privilege < 2:
                yield CommandReturn(text=_ADMIN_ONLY)
                return
            await self.plugin.ensure_ready()
            yield CommandReturn(text=self.plugin.format_catalog())

        @self.subcommand(name="pending", help="列出待审批的动作", usage="actions pending", aliases=["p"])
        async def pending(self, context: ExecuteContext) -> AsyncGenerator[CommandReturn, None]:
            if context.privilege < 2:
                yield CommandReturn(text=_ADMIN_ONLY)
                return
            await self.plugin.ensure_ready()
            items = await self.plugin.service.pending()
            yield CommandReturn(text=self.plugin.format_pending(items))

        @self.subcommand(
            name="approve",
            help="批准并执行一个待审批动作",
            usage="actions approve <审批ID>",
            aliases=["a"],
        )
        async def approve(self, context: ExecuteContext) -> AsyncGenerator[CommandReturn, None]:
            if context.privilege < 2:
                yield CommandReturn(text=_ADMIN_ONLY)
                return
            args = list(context.crt_params or [])
            if not args:
                yield CommandReturn(text="用法：/actions approve <审批ID>（用 /actions pending 查看）")
                return
            await self.plugin.ensure_ready()
            principal = _principal(context)
            res = await self.plugin.service.approve(
                args[0], principal.serialize(), _session_bot_uuid(context)
            )
            if res.get("status") == "executed":
                result_text = json.dumps(res.get("result"), ensure_ascii=False, default=str)
                if len(result_text) > 1200:
                    result_text = result_text[:1200] + "…（已截断）"
                yield CommandReturn(
                    text=f"已批准并执行 {res.get('action')}（审批单 {res.get('approval_id')}）。\n返回：{result_text}"
                )
            else:
                yield CommandReturn(text=f"未能执行：{res.get('error') or res.get('status')}")

        @self.subcommand(
            name="deny",
            help="拒绝一个待审批动作",
            usage="actions deny <审批ID> [原因]",
            aliases=["d"],
        )
        async def deny(self, context: ExecuteContext) -> AsyncGenerator[CommandReturn, None]:
            if context.privilege < 2:
                yield CommandReturn(text=_ADMIN_ONLY)
                return
            args = list(context.crt_params or [])
            if not args:
                yield CommandReturn(text="用法：/actions deny <审批ID> [原因]")
                return
            reason = " ".join(args[1:]) if len(args) > 1 else ""
            await self.plugin.ensure_ready()
            principal = _principal(context)
            res = await self.plugin.service.deny(args[0], principal.serialize(), reason)
            if res.get("status") == "denied":
                yield CommandReturn(text=f"已拒绝 {res.get('action')}（审批单 {res.get('approval_id')}）。")
            else:
                yield CommandReturn(text=f"未能拒绝：{res.get('error') or res.get('status')}")

        @self.subcommand(
            name="audit",
            help="查看审计链尾部，或校验整条链是否被改动（--verify）",
            usage="actions audit [条数 | --verify]",
            aliases=["log"],
        )
        async def audit(self, context: ExecuteContext) -> AsyncGenerator[CommandReturn, None]:
            if context.privilege < 2:
                yield CommandReturn(text=_ADMIN_ONLY)
                return
            args = list(context.crt_params or [])
            await self.plugin.ensure_ready()
            service = self.plugin.service
            if args and args[0] in ("--verify", "-v", "verify"):
                res = await service.verify_audit()
                if res.get("ok"):
                    yield CommandReturn(text=f"审计链校验通过：共 {res.get('checked', 0)} 条记录，哈希连续、未被改动。")
                else:
                    yield CommandReturn(
                        text=f"审计链校验失败：在第 {res.get('broken_at')} 条附近断开（{res.get('reason')}），共 {res.get('checked', 0)} 条。"
                    )
                return
            n = 10
            if args:
                try:
                    n = max(1, min(50, int(args[0])))
                except ValueError:
                    yield CommandReturn(text="用法：/actions audit [条数 | --verify]")
                    return
            yield CommandReturn(text=self.plugin.format_audit(service.audit_tail(n)))

        @self.subcommand(
            name="run",
            help="以管理员身份手动发起一个动作（L2 仍需再 approve）",
            usage="actions run <动作名> [JSON 参数]",
            aliases=["r"],
        )
        async def run(self, context: ExecuteContext) -> AsyncGenerator[CommandReturn, None]:
            if context.privilege < 2:
                yield CommandReturn(text=_ADMIN_ONLY)
                return
            args = list(context.crt_params or [])
            if not args:
                yield CommandReturn(text='用法：/actions run <动作名> [JSON 参数]，例如 /actions run get_group_list')
                return
            await self.plugin.ensure_ready()
            action = args[0]
            params = {}
            if len(args) > 1:
                raw = " ".join(args[1:])
                try:
                    params = json.loads(raw)
                except Exception:
                    yield CommandReturn(text="参数不是合法 JSON。例如：/actions run get_group_member_list {\"group_id\":\"123456\"}")
                    return
            principal = _principal(context)
            res = await self.plugin.service.request(
                action, params, principal, _session_bot_uuid(context)
            )
            status = res.get("status")
            if status == "pending_approval":
                yield CommandReturn(
                    text=(
                        f"{res.get('action')} 属于{res.get('risk_label', '需审批')}动作，已生成审批单 {res.get('approval_id')}"
                        f"（{res.get('expires_in_s')}s 内有效）。\n摘要：{res.get('summary')}\n"
                        f"确认无误请发送：/actions approve {res.get('approval_id')}"
                    )
                )
                return
            if status == "executed":
                result_text = json.dumps(res.get("result"), ensure_ascii=False, default=str)
                if len(result_text) > 1200:
                    result_text = result_text[:1200] + "…（已截断）"
                dropped = res.get("dropped_params")
                note = f"\n（已忽略未声明参数：{', '.join(dropped)}）" if dropped else ""
                yield CommandReturn(text=f"已执行 {action}。\n返回：{result_text}{note}")
                return
            yield CommandReturn(text=f"未执行（{status}）：{res.get('error') or ''}".rstrip())

        @self.subcommand(
            name="sync-cards",
            help="给所有 QQ 群重新设置机器人群名片",
            usage="actions sync-cards [名字]",
            aliases=["cards", "group-cards"],
        )
        async def sync_cards(self, context: ExecuteContext) -> AsyncGenerator[CommandReturn, None]:
            if context.privilege < 2:
                yield CommandReturn(text=_ADMIN_ONLY)
                return
            args = list(context.crt_params or [])
            name = " ".join(args).strip() if args else None
            await self.plugin.ensure_ready()
            try:
                res = await self.plugin.sync_group_cards(name)
            except Exception as e:
                yield CommandReturn(text=f"群名片同步失败：{e}")
                return
            yield CommandReturn(text=self.plugin.format_card_sync(res))

        @self.subcommand(
            name="whoami",
            help="查看自己的账号 ID 与权限档位（用于配置 authorized_qq）",
            usage="actions whoami",
            aliases=["id"],
        )
        async def whoami(self, context: ExecuteContext) -> AsyncGenerator[CommandReturn, None]:
            if context.privilege < 2:
                yield CommandReturn(text=_ADMIN_ONLY)
                return
            await self.plugin.ensure_ready()
            sender = str(getattr(context, "sender_id", "") or "")
            policy = self.plugin.service.policy
            in_list = sender in policy.authorized_qq
            yield CommandReturn(
                text=(
                    f"你的账号 ID：{sender or '未知'}\n"
                    f"命令权限级别：{getattr(context, 'privilege', 0)}（>=2 为管理员）\n"
                    f"是否在 authorized_qq 中：{'是' if in_list else '否'}"
                )
            )