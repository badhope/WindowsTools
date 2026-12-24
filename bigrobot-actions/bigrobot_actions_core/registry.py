"""LangBot 平台动作注册表：动作定义、参数白名单、风险分级。

移植自 BigRobot `core/actions/registry.py`（MIT），但把动作面从「OneBot v11 的 51 个
action」收敛到 **LangBot 4.12 的 aiocqhttp 适配器实际支持的平台 API**：
`call_platform_api(bot_uuid, action, params)` 只接受适配器声明的方法名，直接照搬
OneBot 动作名会在运行时报 NotSupportedError。

风险分级（与 BigRobot 一致，是放行策略而不是装饰）：
    L0 只读   —— 查询类，可被 Agent 自主调用
    L1 可逆写 —— 发消息 / 撤回 / 禁言 / 改名片等，可撤销或影响有限
    L2 破坏性 —— 踢人 / 退群 / 提权 / 专属头衔，永远需要人工确认

每个动作带参数白名单：未声明的参数直接丢弃，防止把额外字段透传给协议端。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

Risk = Literal[0, 1, 2]

RISK_L0: Risk = 0
RISK_L1: Risk = 1
RISK_L2: Risk = 2
RISK_LABEL = {RISK_L0: "只读", RISK_L1: "可逆写", RISK_L2: "破坏性"}

# kind 决定执行方式：
#   local   —— 插件本地完成（now）
#   adapter —— plugin.call_platform_api(bot_uuid, api, params)
#   raw     —— aiocqhttp 适配器的 call_platform_api 白名单（plugin.call_platform_api(bot_uuid, "call_platform_api", {"action": api, "params": params})）
#   send    —— plugin.send_message(bot_uuid, target_type, target_id, MessageChain)
KIND_LOCAL = "local"
KIND_ADAPTER = "adapter"
KIND_RAW = "raw"
KIND_SEND = "send"


@dataclass(frozen=True)
class ActionSpec:
    name: str
    summary: str
    risk: Risk
    api: str = ""
    kind: str = KIND_ADAPTER
    args: tuple[str, ...] = ()
    required: tuple[str, ...] = ()
    group: str = "general"

    @property
    def requires_approval(self) -> bool:
        """L2 永远需要审批；这是硬规则，不接受配置覆盖。"""
        return self.risk == RISK_L2


_SPECS: list[ActionSpec] = [
    # ===== L0：本地与账号自检 =====
    ActionSpec("now", "获取当前本机时间（只读，不经过协议端）", RISK_L0,
               kind=KIND_LOCAL, group="system"),
    ActionSpec("get_login_info", "查询机器人自身账号信息", RISK_L0,
               api="get_login_info", kind=KIND_RAW, group="account"),
    ActionSpec("get_status", "查询协议端运行状态", RISK_L0,
               api="get_status", kind=KIND_RAW, group="account"),
    ActionSpec("get_version_info", "查询协议端版本", RISK_L0,
               api="get_version_info", kind=KIND_RAW, group="account"),

    # ===== L0：群与好友信息 =====
    ActionSpec("get_group_list", "获取机器人加入的群列表", RISK_L0,
               api="get_group_list", group="group"),
    ActionSpec("get_group_info", "获取单个群的信息", RISK_L0,
               api="get_group_info", args=("group_id",), required=("group_id",), group="group"),
    ActionSpec("get_group_member_list", "获取群成员列表", RISK_L0,
               api="get_group_member_list", args=("group_id",), required=("group_id",), group="group"),
    ActionSpec("get_group_member_info", "获取单个群成员信息", RISK_L0,
               api="get_group_member_info", args=("group_id", "user_id"),
               required=("group_id", "user_id"), group="group"),
    ActionSpec("get_group_honor_info", "获取群荣誉信息（群主/管理员/龙王等）", RISK_L0,
               api="get_group_honor_info", kind=KIND_RAW, args=("group_id", "type"),
               required=("group_id",), group="group"),
    ActionSpec("get_friend_list", "获取好友列表", RISK_L0,
               api="get_friend_list", group="friend"),
    ActionSpec("get_user_info", "获取用户资料", RISK_L0,
               api="get_user_info", args=("user_id",), required=("user_id",), group="friend"),

    # ===== L0：消息与图片 =====
    ActionSpec("get_message", "按消息 ID 获取消息内容", RISK_L0,
               api="get_message", args=("chat_type", "chat_id", "message_id"),
               required=("chat_type", "chat_id", "message_id"), group="message"),
    ActionSpec("get_forward_msg", "获取合并转发消息内容", RISK_L0,
               api="get_forward_msg", kind=KIND_RAW, args=("id", "message_id"),
               required=(), group="message"),
    ActionSpec("get_image", "按 file 标识获取图片", RISK_L0,
               api="get_image", kind=KIND_RAW, args=("file",), required=("file",), group="message"),
    ActionSpec("get_record", "按 file 标识获取语音", RISK_L0,
               api="get_record", kind=KIND_RAW, args=("file", "out_format"),
               required=("file",), group="message"),
    ActionSpec("can_send_image", "查询当前是否允许发图片", RISK_L0,
               api="can_send_image", kind=KIND_RAW, group="message"),
    ActionSpec("can_send_record", "查询当前是否允许发语音", RISK_L0,
               api="can_send_record", kind=KIND_RAW, group="message"),

    # ===== L1：消息发送 =====
    ActionSpec("send_message", "发送文本消息（target_type: group / person）", RISK_L1,
               kind=KIND_SEND, args=("target_type", "target_id", "message"),
               required=("target_type", "target_id", "message"), group="message"),
    ActionSpec("delete_message", "撤回消息", RISK_L1,
               api="delete_message", args=("chat_type", "chat_id", "message_id"),
               required=("chat_type", "chat_id", "message_id"), group="message"),
    ActionSpec("send_group_forward_msg", "发送合并转发消息（群）", RISK_L1,
               api="send_group_forward_msg", kind=KIND_RAW, args=("group_id", "messages"),
               required=("group_id", "messages"), group="message"),

    # ===== L1：群管理（可逆） =====
    ActionSpec("mute_member", "群禁言（duration 秒；0 交给适配器默认值）", RISK_L1,
               api="mute_member", args=("group_id", "user_id", "duration"),
               required=("group_id", "user_id", "duration"), group="group_admin"),
    ActionSpec("unmute_member", "解除群成员禁言", RISK_L1,
               api="unmute_member", args=("group_id", "user_id"),
               required=("group_id", "user_id"), group="group_admin"),
    ActionSpec("set_group_card", "修改群名片", RISK_L1,
               api="set_group_card", kind=KIND_RAW, args=("group_id", "user_id", "card"),
               required=("group_id", "user_id"), group="group_admin"),
    ActionSpec("set_group_name", "修改群名称", RISK_L1,
               api="set_group_name", args=("group_id", "name"),
               required=("group_id", "name"), group="group_admin"),
    ActionSpec("set_group_whole_ban", "全员禁言开关（enable: true/false）", RISK_L1,
               api="set_group_whole_ban", kind=KIND_RAW, args=("group_id", "enable"),
               required=("group_id", "enable"), group="group_admin"),

    # ===== L1：请求处理 =====
    ActionSpec("approve_friend_request", "处理加好友请求", RISK_L1,
               api="approve_friend_request", args=("request_id", "approve", "remark"),
               required=("request_id", "approve"), group="request"),
    ActionSpec("approve_group_invite", "处理加群邀请/请求", RISK_L1,
               api="approve_group_invite", args=("request_id", "approve"),
               required=("request_id", "approve"), group="request"),

    # ===== L2：破坏性（永远需要人工确认） =====
    ActionSpec("kick_member", "将成员移出群聊", RISK_L2,
               api="kick_member", args=("group_id", "user_id"),
               required=("group_id", "user_id"), group="destructive"),
    ActionSpec("leave_group", "机器人退出群聊", RISK_L2,
               api="leave_group", args=("group_id",), required=("group_id",),
               group="destructive"),
    ActionSpec("set_group_admin", "设置/取消群管理员（提权）", RISK_L2,
               api="set_group_admin", kind=KIND_RAW, args=("group_id", "user_id", "enable"),
               required=("group_id", "user_id", "enable"), group="destructive"),
    ActionSpec("set_group_special_title", "设置群成员专属头衔", RISK_L2,
               api="set_group_special_title", kind=KIND_RAW,
               args=("group_id", "user_id", "special_title"),
               required=("group_id", "user_id"), group="destructive"),
]

REGISTRY: dict[str, ActionSpec] = {s.name: s for s in _SPECS}

# 爆炸半径硬阈值：这些动作在任何档位都必须人工确认（仍受 l2_enabled 总开关约束）
FORCED_APPROVAL_ALWAYS = frozenset({"leave_group"})

# 默认允许 Agent 自主执行的动作（全部只读）
DEFAULT_AGENT_ACTIONS = frozenset(s.name for s in _SPECS if s.risk == RISK_L0)


class UnknownAction(ValueError):
    pass


class InvalidParams(ValueError):
    pass


def get_spec(name: str) -> ActionSpec:
    spec = REGISTRY.get((name or "").strip())
    if spec is None:
        raise UnknownAction(name)
    return spec


def validate_params(spec: ActionSpec, params: dict) -> tuple[dict, list[str]]:
    """只保留声明过的参数，校验必填项。返回 (cleaned, dropped_names)。"""
    if params is None:
        params = {}
    if not isinstance(params, dict):
        raise InvalidParams("params 必须是对象")
    allowed = set(spec.args)
    cleaned = {k: v for k, v in params.items() if k in allowed}
    missing = [k for k in spec.required if cleaned.get(k) in (None, "")]
    if missing:
        raise InvalidParams(f"缺少必填参数：{', '.join(missing)}")
    dropped = sorted(set(params) - allowed)
    return cleaned, dropped


def catalog(risk: int | None = None) -> list[dict]:
    """给控制台 / LLM 看的动作清单。"""
    items = sorted(REGISTRY.values(), key=lambda s: (s.risk, s.group, s.name))
    if risk is not None:
        items = [s for s in items if s.risk == risk]
    return [
        {
            "name": s.name,
            "summary": s.summary,
            "risk": s.risk,
            "risk_label": RISK_LABEL[s.risk],
            "group": s.group,
            "args": list(s.args),
            "required": list(s.required),
            "requires_approval": s.requires_approval,
        }
        for s in items
    ]


def risk_summary() -> dict[str, int]:
    counts = {RISK_L0: 0, RISK_L1: 0, RISK_L2: 0}
    for s in REGISTRY.values():
        counts[s.risk] += 1
    return {"L0": counts[RISK_L0], "L1": counts[RISK_L1], "L2": counts[RISK_L2]}