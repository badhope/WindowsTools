"""动作授权：部署档位 × 触发者档位 → 是否放行 / 是否需要审批。

移植自 BigRobot `core/actions/authz.py`（MIT）。三条硬规则不变：
1. 取「部署档位」与「触发者档位」的较小值作为有效档位；
2. L0 只读永远放行；L2 破坏性动作任何档位都必须审批（且受 l2_enabled 总开关约束）；
3. 「被授权 QQ」可以按部署档位放行 L1；陌生 QQ 触发 Agent 时只读。

区别：BigRobot 从环境变量读策略，这里由插件配置构造 Policy。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from .registry import (
    RISK_L0,
    RISK_L1,
    RISK_L2,
    ActionSpec,
)

# Principal kinds
PRINCIPAL_QQ = "qq"
PRINCIPAL_AGENT = "agent"
PRINCIPAL_ADMIN = "admin"
PRINCIPAL_SCHEDULE = "schedule"

TIER_T0 = 0   # 只读
TIER_T1 = 1   # 辅助
TIER_T2 = 2   # 运营
TIER_T3 = 3   # 自治（需显式双开关）


@dataclass(frozen=True)
class Principal:
    kind: str
    ident: str = ""
    origin: Optional["Principal"] = None

    def serialize(self) -> str:
        base = f"{self.kind}:{self.ident}" if self.ident else self.kind
        if self.origin is not None:
            return f"{base}@{self.origin.serialize()}"
        return base

    @property
    def label(self) -> str:
        if self.kind == PRINCIPAL_AGENT and self.origin is not None:
            return f"agent({self.origin.serialize()})"
        return self.serialize()


_ADMIN_ALIASES = {"admin", "operator", "owner", "master", "主人", "管理员"}
_AGENT_ALIASES = {"agent", "bot", "llm", "ai"}
_QQ_ALIASES = {"qq", "user", "friend", "群友"}


def parse_serialized(raw: str) -> Optional[Principal]:
    """解析 `kind[:ident][@origin]`，例如 `admin:10001`、`agent@qq:20002`。"""
    text = (raw or "").strip()
    if not text:
        return None
    origin = None
    if "@" in text:
        left, _, right = text.partition("@")
        origin = parse_serialized(right)
        text = left
    kind, _, ident = text.partition(":")
    kind = kind.strip().lower()
    if kind in _AGENT_ALIASES:
        kind = PRINCIPAL_AGENT
    elif kind in _QQ_ALIASES:
        kind = PRINCIPAL_QQ
    elif kind in _ADMIN_ALIASES:
        kind = PRINCIPAL_ADMIN
    elif kind == PRINCIPAL_SCHEDULE:
        kind = PRINCIPAL_SCHEDULE
    else:
        return None
    return Principal(kind=kind, ident=ident.strip(), origin=origin)


@dataclass(frozen=True)
class Policy:
    deployment_tier: int = TIER_T1
    allow_tier3: bool = False
    authorized_qq: frozenset[str] = field(default_factory=frozenset)
    l2_enabled: bool = False
    t1_allowlist: frozenset[str] = field(default_factory=frozenset)
    forced_approval: frozenset[str] = field(default_factory=frozenset)


@dataclass(frozen=True)
class Decision:
    allowed: bool
    needs_approval: bool = False
    reason: str = ""

    @property
    def denied(self) -> bool:
        return not self.allowed


def _is_trusted_human(principal: Principal | None) -> bool:
    return principal is not None and principal.kind in (PRINCIPAL_ADMIN, PRINCIPAL_SCHEDULE)


def _origin_qq(principal: Principal) -> Optional[str]:
    origin = principal.origin
    if origin is not None and origin.kind == PRINCIPAL_QQ and origin.ident:
        return origin.ident
    return None


def effective_agent_tier(principal: Principal, policy: Policy) -> int:
    if principal.kind != PRINCIPAL_AGENT:
        return TIER_T3 if _is_trusted_human(principal) else TIER_T1
    tier = policy.deployment_tier
    if not isinstance(tier, int):
        tier = TIER_T1
    tier = max(TIER_T0, min(TIER_T3, tier))
    if tier == TIER_T3 and not policy.allow_tier3:
        tier = TIER_T1
    origin = principal.origin
    if origin is None:
        return TIER_T0
    if _is_trusted_human(origin):
        return tier
    if origin.kind == PRINCIPAL_QQ and origin.ident in policy.authorized_qq:
        return tier
    return TIER_T0


def can_request_destructive(principal: Principal, policy: Policy) -> bool:
    if not policy.l2_enabled:
        return False
    if _is_trusted_human(principal):
        return True
    if principal.kind == PRINCIPAL_QQ:
        return principal.ident in policy.authorized_qq
    if principal.kind == PRINCIPAL_AGENT:
        if effective_agent_tier(principal, policy) < TIER_T1:
            return False
        origin = principal.origin
        if origin is None:
            return False
        if _is_trusted_human(origin):
            return True
        return origin.kind == PRINCIPAL_QQ and origin.ident in policy.authorized_qq
    return False


def decide(spec: ActionSpec, principal: Principal, policy: Policy) -> Decision:
    # ===== L2：任何档位都要审批 =====
    if spec.risk == RISK_L2:
        if not policy.l2_enabled:
            return Decision(False, False, "L2 破坏性动作未启用（把插件配置里的 l2_enabled 打开才会进入审批）")
        if not can_request_destructive(principal, policy):
            return Decision(False, False, "触发者无权请求 L2 破坏性动作，或部署档位不足")
        return Decision(True, True, "L2 破坏性动作，需要人工审批")

    # ===== 爆炸半径硬阈值：名单内动作无论档位一律进审批 =====
    if spec.name in policy.forced_approval:
        if not can_request_destructive(principal, policy):
            return Decision(False, False, f"{spec.name} 属于强制审批动作，当前触发者/开关不允许")
        return Decision(True, True, f"{spec.name} 属于强制审批动作，需要人工确认")

    # ===== 可信人类（管理员 / 定时任务自身）：按部署档位放行 =====
    if _is_trusted_human(principal):
        return Decision(True, False, "可信人类直接放行")

    # ===== 被授权 QQ：可避开 Agent 委派限制，直接按人处理 =====
    if principal.kind == PRINCIPAL_QQ:
        if principal.ident in policy.authorized_qq:
            return Decision(True, False, "被授权 QQ 直接放行")
        if spec.risk == RISK_L0:
            return Decision(True, False, "L0 只读动作放行")
        return Decision(False, False, "未被授权的 QQ 不能执行写动作")

    # ===== Agent 触发：按有效档位 + t1_allowlist =====
    if principal.kind == PRINCIPAL_AGENT:
        if spec.risk == RISK_L0:
            return Decision(True, False, "L0 只读动作放行")
        tier = effective_agent_tier(principal, policy)
        if tier >= TIER_T2:
            return Decision(True, False, "Agent 档位 >= T2，放行 L1 动作")
        if tier == TIER_T1 and spec.name in policy.t1_allowlist:
            return Decision(True, False, "动作在 t1_allowlist 中，T1 档位放行")
        origin = _origin_qq(principal) or "未知来源"
        return Decision(
            False,
            False,
            f"拒绝：Agent 有效档位 T{tier}，L1 动作未获授权（触发者 {origin}）",
        )

    return Decision(False, False, f"未知触发者类型：{principal.kind}")


def policy_from_config(cfg: dict, forced_approval: frozenset[str] = frozenset()) -> Policy:
    """从 LangBot 插件配置构造策略（宽容解析：坏值退回默认）。"""
    def _int(v, default):
        try:
            return int(v)
        except (TypeError, ValueError):
            return default

    def _bool(v, default):
        if isinstance(v, bool):
            return v
        if isinstance(v, str):
            return v.strip().lower() in ("1", "true", "yes", "on", "是")
        return default

    return Policy(
        deployment_tier=max(0, min(3, _int(cfg.get("deployment_tier"), 1))),
        allow_tier3=_bool(cfg.get("allow_tier3"), False),
        authorized_qq=frozenset(_split_list(cfg.get("authorized_qq", ""))),
        l2_enabled=_bool(cfg.get("l2_enabled"), False),
        t1_allowlist=frozenset(_split_list(cfg.get("t1_allowlist", ""))),
        forced_approval=forced_approval,
    )


def _split_list(raw) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, (list, tuple, set)):
        parts = [str(x) for x in raw]
    else:
        raw = str(raw).replace("，", ",").replace(";", ",").replace("；", ",").replace("\n", ",")
        parts = raw.split(",")
    out = []
    for p in parts:
        for token in p.split():
            token = token.strip()
            if token:
                out.append(token)
    return out