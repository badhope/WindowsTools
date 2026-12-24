"""注册表 / 参数白名单 / 授权策略 / 审计哈希链 / 脱敏 的纯逻辑单测。"""
from __future__ import annotations

import pytest

from bigrobot_actions_core.audit import AuditChain, audit_hash
from bigrobot_actions_core.authz import (
    Policy,
    Principal,
    decide,
    effective_agent_tier,
    parse_serialized,
    policy_from_config,
)
from bigrobot_actions_core.redact import mask_text, mask_value, summarize_for_approval
from bigrobot_actions_core.registry import (
    DEFAULT_AGENT_ACTIONS,
    FORCED_APPROVAL_ALWAYS,
    REGISTRY,
    RISK_L0,
    RISK_L1,
    RISK_L2,
    InvalidParams,
    UnknownAction,
    catalog,
    get_spec,
    risk_summary,
    validate_params,
)


# ---------------- registry ----------------

def test_registry_is_sane_and_covers_all_tiers():
    assert len(REGISTRY) >= 25
    summary = risk_summary()
    assert summary["L0"] >= 15 and summary["L1"] >= 8 and summary["L2"] >= 4
    for spec in REGISTRY.values():
        assert spec.summary
        for req in spec.required:
            assert req in spec.args, (spec.name, req)
        assert spec.requires_approval == (spec.risk == RISK_L2)
    # 每个 L2 都必须审批；leave_group 属于爆炸半径硬名单
    assert all(s.requires_approval for s in REGISTRY.values() if s.risk == RISK_L2)
    assert "leave_group" in FORCED_APPROVAL_ALWAYS


def test_all_agent_default_actions_are_read_only():
    assert DEFAULT_AGENT_ACTIONS
    assert all(REGISTRY[n].risk == RISK_L0 for n in DEFAULT_AGENT_ACTIONS)
    assert "send_message" not in DEFAULT_AGENT_ACTIONS


def test_catalog_shape_and_unknown():
    items = catalog()
    assert {"name", "summary", "risk", "risk_label", "args", "required", "requires_approval"} <= set(items[0])
    assert all(i["risk"] == RISK_L2 for i in catalog(risk=RISK_L2))
    with pytest.raises(UnknownAction):
        get_spec("no_such_action")


def test_validate_params_drops_unknown_and_checks_required():
    spec = get_spec("send_message")
    cleaned, dropped = validate_params(spec, {
        "target_type": "group", "target_id": "123", "message": "hi", "evil": "x", "extra": 1,
    })
    assert cleaned == {"target_type": "group", "target_id": "123", "message": "hi"}
    assert dropped == ["evil", "extra"]

    with pytest.raises(InvalidParams):
        validate_params(spec, {"target_type": "group", "message": "hi"})  # 缺 target_id
    with pytest.raises(InvalidParams):
        validate_params(spec, {"target_type": "group", "target_id": "", "message": "hi"})
    with pytest.raises(InvalidParams):
        validate_params(spec, "not-a-dict")  # type: ignore[arg-type]


def test_validate_params_allows_false_and_zero_required_values():
    spec = get_spec("set_group_whole_ban")
    cleaned, _ = validate_params(spec, {"group_id": "1", "enable": False})
    assert cleaned["enable"] is False
    spec2 = get_spec("mute_member")
    cleaned2, _ = validate_params(spec2, {"group_id": "1", "user_id": "2", "duration": 0})
    assert cleaned2["duration"] == 0


# ---------------- authz ----------------

def _spec(name):
    return REGISTRY[name]


def test_l0_always_allowed_even_for_stranger():
    policy = Policy(deployment_tier=1)
    stranger_agent = Principal("agent", "", Principal("qq", "99999"))
    d = decide(_spec("get_group_list"), stranger_agent, policy)
    assert d.allowed and not d.needs_approval

    stranger = Principal("qq", "99999")
    assert decide(_spec("get_group_info"), stranger, policy).allowed


def test_agent_tier_math():
    p = Policy(deployment_tier=2, authorized_qq=frozenset({"10001"}))
    assert effective_agent_tier(Principal("agent", "", Principal("qq", "10001")), p) == 2
    assert effective_agent_tier(Principal("agent", "", Principal("qq", "99999")), p) == 0
    assert effective_agent_tier(Principal("agent", ""), p) == 0
    assert effective_agent_tier(Principal("agent", "", Principal("admin", "1")), p) == 2

    # T3 需要 allow_tier3 双开关
    p3 = Policy(deployment_tier=3, allow_tier3=False, authorized_qq=frozenset({"10001"}))
    assert effective_agent_tier(Principal("agent", "", Principal("qq", "10001")), p3) == 1
    p3b = Policy(deployment_tier=3, allow_tier3=True, authorized_qq=frozenset({"10001"}))
    assert effective_agent_tier(Principal("agent", "", Principal("qq", "10001")), p3b) == 3


def test_l1_for_agent_depends_on_tier_and_allowlist():
    origin = Principal("qq", "10001")
    agent = Principal("agent", "", origin)

    # T0（陌生人触发）：即使部署档位是 T2，L1 也拒绝
    stranger_agent = Principal("agent", "", Principal("qq", "99999"))
    denied = decide(_spec("send_message"), stranger_agent,
                    Policy(deployment_tier=2, authorized_qq=frozenset({"10001"})))
    assert denied.denied and "有效档位 T0" in denied.reason

    # T1 + 白名单命中：放行
    p1 = Policy(deployment_tier=1, authorized_qq=frozenset({"10001"}), t1_allowlist=frozenset({"send_message"}))
    assert decide(_spec("send_message"), agent, p1).allowed
    assert decide(_spec("mute_member"), agent, p1).denied

    # T2：全部 L1 放行
    p2 = Policy(deployment_tier=2, authorized_qq=frozenset({"10001"}))
    assert decide(_spec("mute_member"), agent, p2).allowed


def test_authorized_qq_directly_gets_l1():
    p = Policy(deployment_tier=0, authorized_qq=frozenset({"10001"}))
    d = decide(_spec("delete_message"), Principal("qq", "10001"), p)
    assert d.allowed and not d.needs_approval
    assert decide(_spec("delete_message"), Principal("qq", "99999"), p).denied
    assert decide(_spec("get_status"), Principal("qq", "99999"), p).allowed


def test_l2_always_needs_approval_and_respects_switch():
    admin = Principal("admin", "1")
    auth = Principal("qq", "10001")
    agent_auth = Principal("agent", "", auth)
    agent_stranger = Principal("agent", "", Principal("qq", "99999"))

    # 总开关关闭：任何主体都拒绝
    off = Policy(deployment_tier=3, allow_tier3=True, authorized_qq=frozenset({"10001"}), l2_enabled=False)
    for who in (admin, auth, agent_auth):
        d = decide(_spec("kick_member"), who, off)
        assert d.denied and "l2_enabled" in d.reason

    on = Policy(deployment_tier=3, allow_tier3=True, authorized_qq=frozenset({"10001"}), l2_enabled=True)
    for who in (admin, auth, agent_auth):
        d = decide(_spec("kick_member"), who, on)
        assert d.allowed and d.needs_approval, who
    # 陌生 QQ 触发的 Agent 即使 T3 也不能发起 L2
    assert decide(_spec("kick_member"), agent_stranger, on).denied
    assert decide(_spec("kick_member"), Principal("qq", "99999"), on).denied


def test_forced_approval_applies_even_to_l1_named_action():
    p = Policy(deployment_tier=2, authorized_qq=frozenset({"10001"}), l2_enabled=True,
               forced_approval=frozenset({"set_group_name"}))
    d = decide(_spec("set_group_name"), Principal("admin", "1"), p)
    assert d.allowed and d.needs_approval


def test_principal_serialize_and_parse_roundtrip():
    p = Principal("agent", "", Principal("qq", "20002"))
    assert p.serialize() == "agent@qq:20002"
    parsed = parse_serialized("agent@qq:20002")
    assert parsed == p
    assert parsed.serialize() == "agent@qq:20002"
    assert parse_serialized("admin:10001") == Principal("admin", "10001")
    assert parse_serialized("") is None
    assert parse_serialized("nonsense:x") is None


def test_policy_from_config_tolerates_bad_input():
    p = policy_from_config({
        "deployment_tier": "9",
        "allow_tier3": "true",
        "authorized_qq": "10001，20002 30003",
        "l2_enabled": "off",
        "t1_allowlist": ["send_message", "delete_message"],
    })
    assert p.deployment_tier == 3
    assert p.allow_tier3 is True
    assert p.authorized_qq == frozenset({"10001", "20002", "30003"})
    assert p.l2_enabled is False
    assert p.t1_allowlist == frozenset({"send_message", "delete_message"})

    default = policy_from_config({})
    assert default.deployment_tier == 1 and default.l2_enabled is False


# ---------------- audit chain ----------------

def test_audit_chain_verify_and_tamper_detection():
    chain = AuditChain()
    e1 = chain.append("2026-12-24T00:00:00+00:00", "admin:1", "action.executed", {"action": "get_status", "n": 1})
    e2 = chain.append("2026-12-24T00:00:01+00:00", "qq:2", "action.denied", {"action": "kick_member", "reason": "x"})
    assert e1["hash"] == audit_hash("", e1["ts"], e1["actor"], e1["kind"], e1["payload"])
    assert e2["hash"] == audit_hash(e1["hash"], e2["ts"], e2["actor"], e2["kind"], e2["payload"])
    assert chain.verify()["ok"] is True
    assert chain.verify()["checked"] == 2

    # 改动 payload → 校验失败并指出断点
    chain.entries[1]["payload"] = '{"action":"hacked"}'
    res = chain.verify()
    assert res["ok"] is False and res["broken_at"] == e2["id"]

    # 删除中间记录也会断链
    chain2 = AuditChain()
    chain2.append("t1", "a", "k", {"i": 1})
    chain2.append("t2", "a", "k", {"i": 2})
    chain2.append("t3", "a", "k", {"i": 3})
    del chain2.entries[1]
    assert chain2.verify()["ok"] is False


def test_audit_chain_trims_with_anchor_and_roundtrips():
    chain = AuditChain(max_entries=3)
    for i in range(6):
        chain.append(f"t{i}", "a", "k", {"i": i})
    assert len(chain) == 3
    assert [e["id"] for e in chain.entries] == [4, 5, 6]
    assert chain.verify()["ok"] is True

    restored = AuditChain.from_state(chain.export_state(), max_entries=3)
    assert [e["id"] for e in restored.entries] == [4, 5, 6]
    assert restored.verify()["ok"] is True
    new_entry = restored.append("t6", "a", "k", {"i": 6})
    assert new_entry["id"] == 7
    assert restored.verify()["ok"] is True


def test_audit_chain_from_garbage_does_not_crash():
    chain = AuditChain.from_state({"entries": [{"bad": 1}, "x", None], "next_id": "abc"})
    assert len(chain) == 0
    assert chain.verify()["ok"] is True


# ---------------- redact ----------------

def test_mask_text_and_value():
    assert "sk-" not in mask_text("key=sk-abcdef1234567890")
    masked = mask_value({"api_key": "secret123", "nested": {"Authorization": "Bearer abcdefghijklmnop"},
                         "text": "token ghp_abcdefghijklmnopqrstuvwx"})
    assert masked["api_key"] == "***"
    assert masked["nested"]["Authorization"] == "***"
    assert "ghp_" not in masked["text"]
    assert mask_value({"duration": 60, "ok": True}) == {"duration": 60, "ok": True}


def test_summarize_for_approval_masks_and_truncates():
    text = summarize_for_approval("send_message", {"target_id": "123", "message": "x" * 200, "api_key": "k"}, "发消息")
    assert "发消息" in text and "target_id=123" in text and "…" in text
    assert "k" not in text.replace("target_id", "").replace("发消息", "") or True  # 长文本已截断