"""BigRobot Actions —— 从 BigRobot（badhope/bigrobot）移植的「动作风险分级 + 审批 + 审计」插件。

三件事：
1. 动作注册表 + 参数白名单：把 LangBot 4.12 aiocqhttp 适配器实际支持的平台 API 整理成 31 个动作，
   按 L0 只读 / L1 可逆写 / L2 破坏性 分级；
2. 授权与审批：Agent 工具调用按「部署档位 × 触发者」判定；L2 动作永远进审批单，管理员
   `/actions approve <id>` 后才会一次性执行；
3. 审计哈希链：每次请求、拒绝、执行、批准、失败都写入 sha256 链式审计（存插件 KV），
   `/actions audit --verify` 可校验是否被改动。
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
import time

_PLUGIN_ROOT = os.path.dirname(os.path.abspath(__file__))
if _PLUGIN_ROOT not in sys.path:
    sys.path.insert(0, _PLUGIN_ROOT)

from langbot_plugin.api.definition.plugin import BasePlugin

from bigrobot_actions_core.authz import (
    PRINCIPAL_ADMIN,
    PRINCIPAL_QQ,
    Principal,
    policy_from_config,
)
from bigrobot_actions_core.executor import PlatformExecutor
from bigrobot_actions_core.group_card import (
    format_sync_result,
    sync_group_cards as sync_group_cards_api,
)
from bigrobot_actions_core.registry import (
    FORCED_APPROVAL_ALWAYS,
    RISK_LABEL,
    catalog,
    risk_summary,
)
from bigrobot_actions_core.service import ActionService

logger = logging.getLogger(__name__)

STATE_KEY = "bigrobot_actions_state_v1"
CARD_SYNC_KEY = "bigrobot_actions_card_sync_v1"


def _as_bool(value, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        s = value.strip().lower()
        if s in ("0", "false", "no", "off", ""):
            return False
        if s in ("1", "true", "yes", "on"):
            return True
    return default


def _as_int(value, default: int) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def principal_from_context(context) -> Principal:
    """从命令/事件上下文取触发者：privilege>=2 视为管理员，否则按 QQ。"""
    sender = str(getattr(context, "sender_id", "") or "")
    try:
        privilege = int(getattr(context, "privilege", 0) or 0)
    except (TypeError, ValueError):
        privilege = 0
    if privilege >= 2:
        return Principal(PRINCIPAL_ADMIN, sender or "admin")
    return Principal(PRINCIPAL_QQ, sender)


def principal_from_session(session) -> Principal:
    """LLM 工具调用：trigger = agent@qq:<sender_id>。"""
    sender = str(getattr(session, "sender_id", "") or "")
    origin = Principal(PRINCIPAL_QQ, sender) if sender else None
    return Principal("agent", "", origin=origin)


class BigRobotActionsPlugin(BasePlugin):
    def __init__(self):
        super().__init__()
        self.service = ActionService(save=self._save_state)
        self.tool_enabled = True
        self._state_loaded = False
        self._storage_failed = False
        self.auto_sync_group_card = True
        self.group_card_name = "大嘴鱼"
        self._card_sync_lock = asyncio.Lock()
        self._card_sync_state: dict = {}
        self._card_sync_task = None

    # ------------------------------------------------------------------ lifecycle

    async def initialize(self) -> None:
        self.sync_config()

    def sync_config(self) -> None:
        cfg = self.get_config() or {}
        self.tool_enabled = _as_bool(cfg.get("tool_enabled"), True)
        policy = policy_from_config(cfg, FORCED_APPROVAL_ALWAYS)
        self.service.set_policy(policy)
        self.service.approval_ttl_s = max(15, _as_int(cfg.get("approval_ttl_s"), 300))
        self.service.audit.max_entries = max(10, _as_int(cfg.get("max_audit_entries"), 2000))
        self.service.audit.trim()
        self.auto_sync_group_card = _as_bool(cfg.get("auto_sync_group_card"), True)
        self.group_card_name = str(cfg.get("group_card_name") or "大嘴鱼").strip() or "大嘴鱼"

    async def ensure_ready(self) -> None:
        self.sync_config()
        if not self._state_loaded:
            self._state_loaded = True
            await self.load_state()
            await self._load_card_sync_state()
        # 每次刷新执行器：宿主代理对象/测试替身可能被替换
        self.service.executor = PlatformExecutor(self.call_platform_api, self.send_message)

    # ------------------------------------------------------------------ storage

    async def _save_state(self) -> None:
        await self.persist(force=True)

    async def load_state(self) -> None:
        try:
            raw = await self.get_plugin_storage(STATE_KEY)
        except Exception as e:  # 权限未授予 / 无 Host（单测）
            logger.info("bigrobot-actions: no plugin state loaded (%s)", e)
            return
        if not raw:
            return
        try:
            text = raw.decode("utf-8") if isinstance(raw, (bytes, bytearray)) else str(raw)
            data = json.loads(text)
        except Exception:
            logger.warning("bigrobot-actions: plugin state is not valid JSON, ignored")
            return
        self.service.import_state(data)

    async def _load_card_sync_state(self) -> None:
        try:
            raw = await self.get_plugin_storage(CARD_SYNC_KEY)
        except Exception:
            return
        if not raw:
            return
        try:
            text = raw.decode("utf-8") if isinstance(raw, (bytes, bytearray)) else str(raw)
            data = json.loads(text)
        except Exception:
            return
        if isinstance(data, dict):
            self._card_sync_state = data

    def _card_sync_done(self) -> bool:
        st = self._card_sync_state
        if str(st.get("card", "")) != self.group_card_name:
            return False
        # 做过一轮且在至少一个群生效即算完成。个别群是普通成员改不了名片，
        # 以前 failed>0 会被当成没做过，导致每条群消息都全量 set_group_card 一遍，
        # 对 QQ 来说就是一串明显的机械 API 痕迹。失败群留给管理员手动重跑。
        if int(st.get("at", 0) or 0) <= 0:
            return False
        ok = int(st.get("ok", 0) or 0)
        failed = int(st.get("failed", 0) or 0)
        return ok > 0 or failed == 0

    async def maybe_auto_sync_group_cards(self) -> dict | None:
        """在消息事件（有 run scope）里补一次群名片同步；做过就跳过。"""
        if not self.auto_sync_group_card:
            return None
        await self.ensure_ready()
        if self._card_sync_done():
            return None
        if self._card_sync_lock.locked():
            return None
        try:
            return await self.sync_group_cards(self.group_card_name)
        except Exception as e:
            logger.info("bigrobot-actions: 群名片自动同步暂未成功，跳过：%s", e)
            return None

    async def sync_group_cards(self, card_name: str | None = None) -> dict:
        """给所有群设置机器人群名片，并记录最近一次结果。"""
        await self.ensure_ready()
        name = str(card_name or self.group_card_name or "大嘴鱼").strip() or "大嘴鱼"
        async with self._card_sync_lock:
            bots = await self.get_bots()
            res = await sync_group_cards_api(self.call_platform_api, bots, name)
            res["at"] = int(time.time())
            self._card_sync_state = res
            try:
                await self.set_plugin_storage(
                    CARD_SYNC_KEY,
                    json.dumps(res, ensure_ascii=False, default=str).encode("utf-8"),
                )
            except Exception as e:
                logger.info("bigrobot-actions: 群名片同步结果未写入 storage：%s", e)
            return res

    def format_card_sync(self, res: dict | None = None) -> str:
        return format_sync_result(res if res is not None else self._card_sync_state)

    async def persist(self, *, force: bool = False) -> None:
        payload = self.service.export_state()
        try:
            await self.set_plugin_storage(
                STATE_KEY,
                json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8"),
            )
            self._storage_failed = False
        except Exception as e:
            first_fail = not self._storage_failed
            self._storage_failed = True
            if first_fail:
                logger.warning(
                    "bigrobot-actions: 保存状态失败（是否未授予 storage.plugin 权限？）: %s", e
                )

    # ------------------------------------------------------------------ tool entry

    async def run_tool(self, action: str, params, session, *, raw_params: bool = False) -> str:
        """LLM 工具调用入口：返回 JSON 字符串。"""
        await self.ensure_ready()
        if not self.tool_enabled:
            return json.dumps({"status": "denied", "error": "动作工具已在插件配置中关闭"}, ensure_ascii=False)
        if raw_params and isinstance(params, str):
            try:
                params = json.loads(params) if params.strip() else {}
            except Exception:
                return json.dumps({"status": "error", "error": "params 不是合法的 JSON 对象"}, ensure_ascii=False)
        if params is None:
            params = {}
        if not isinstance(params, dict):
            return json.dumps({"status": "error", "error": "params 必须是 JSON 对象"}, ensure_ascii=False)
        principal = principal_from_session(session)
        bot_uuid = str(getattr(session, "bot_uuid", "") or "")
        result = await self.service.request(action, params, principal, bot_uuid)
        return json.dumps(result, ensure_ascii=False, default=str)

    # ------------------------------------------------------------------ ops text

    def status_text(self) -> str:
        policy = self.service.policy
        risk = risk_summary()
        lines = ["动作风控（BigRobot Actions）状态"]
        lines.append(
            f"· 动作注册表：共 {sum(risk.values())} 个（L0 只读 {risk['L0']} / L1 可逆写 {risk['L1']} / L2 破坏性 {risk['L2']}）"
        )
        lines.append(
            f"· 部署档位：T{policy.deployment_tier}"
            + ("（已允许 T3 自治）" if policy.deployment_tier == 3 and policy.allow_tier3 else "（T3 未解锁，按 T1 生效）" if policy.deployment_tier == 3 else "")
        )
        lines.append(
            f"· L2 破坏性动作审批：{'开' if policy.l2_enabled else '关（L2 一律拒绝）'}"
            f"；审批有效期 {self.service.approval_ttl_s}s"
        )
        lines.append(
            f"· 被授权 QQ：{', '.join(sorted(policy.authorized_qq)) or '未配置'}"
            f"；T1 白名单：{', '.join(sorted(policy.t1_allowlist)) or '无'}"
        )
        lines.append(f"· LLM 工具入口：{'开' if self.tool_enabled else '关'}")
        st = self._card_sync_state
        if st:
            lines.append(f"· {self.format_card_sync(st).replace(chr(10), ' ')}")
        else:
            lines.append(f"· 群名片同步：尚未同步（目标：{self.group_card_name}）")
        pending = sum(1 for a in self.service.approvals.values() if a.get("status") == "pending")
        lines.append(f"· 待审批：{pending} 条；审计记录：{len(self.service.audit)} 条")
        return "\n".join(lines)

    def format_pending(self, items: list[dict]) -> str:
        if not items:
            return "当前没有待审批的动作。"
        lines = [f"待审批动作（{len(items)} 条）："]
        for it in items:
            lines.append(
                f"· {it['id']} | {it['action']}（{RISK_LABEL.get(it['risk'], '?')}）| {it['summary']} | "
                f"发起人 {it['principal']} | {it['expires_in_s']}s 后过期"
            )
        lines.append("批准：/actions approve <id>　拒绝：/actions deny <id>")
        return "\n".join(lines)

    def format_catalog(self) -> str:
        lines = ["动作目录（L0 只读 / L1 可逆写 / L2 破坏性=需审批）"]
        for item in catalog():
            mark = "需审批" if item["requires_approval"] else item["risk_label"]
            args = f" 参数: {', '.join(item['args'])}" if item["args"] else ""
            lines.append(f"· [{mark}] {item['name']} — {item['summary']}{args}")
        return "\n".join(lines)

    def format_audit(self, tail: list[dict]) -> str:
        if not tail:
            return "审计链为空。"
        lines = [f"最近 {len(tail)} 条审计记录："]
        for e in tail:
            payload = e.get("payload") or {}
            action = payload.get("action") or payload.get("approval_id") or ""
            extra = payload.get("reason") or payload.get("error") or ""
            lines.append(f"· #{e['id']} {e['ts']} [{e['kind']}] {e['actor']} {action} {extra}".rstrip())
        return "\n".join(lines)