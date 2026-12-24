"""ActionService 全流程单测：分级放行、审批一次性、过期、篡改检测、失败落审计、状态往返。"""
from __future__ import annotations

import asyncio
import json

from bigrobot_actions_core.authz import Policy, Principal
from bigrobot_actions_core.service import ActionService, params_digest


class FakeClock:
    def __init__(self, t: float = 1_800_000_000.0):
        self.t = t

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += seconds


class RecordingExecutor:
    def __init__(self, result=None, fail: Exception | None = None):
        self.calls: list[tuple] = []
        self.result = result if result is not None else {"ok": True}
        self.fail = fail

    async def __call__(self, spec, params, bot_uuid):
        self.calls.append((spec.name, dict(params), bot_uuid))
        if self.fail is not None:
            raise self.fail
        return self.result


POLICY = Policy(
    deployment_tier=1,
    authorized_qq=frozenset({"10001"}),
    l2_enabled=True,
    t1_allowlist=frozenset({"send_message"}),
)
ADMIN = Principal("admin", "1")
AGENT = Principal("agent", "", Principal("qq", "10001"))
STRANGER_AGENT = Principal("agent", "", Principal("qq", "99999"))


def _svc(executor=None, clock=None, **kw):
    saves = []

    async def save():
        saves.append(1)

    svc = ActionService(
        kw.pop("policy", POLICY),
        executor=executor if executor is not None else RecordingExecutor(),
        now=clock or FakeClock(),
        save=save,
        **kw,
    )
    return svc, saves


def run(coro):
    return asyncio.run(coro)


def test_l0_agent_executes_directly_and_audits():
    ex = RecordingExecutor(result={"groups": [{"group_id": 1}]})
    svc, saves = _svc(ex)
    res = run(svc.request("get_group_list", {}, AGENT, "bot-1"))
    assert res["status"] == "executed"
    assert res["result"] == {"groups": [{"group_id": 1}]}
    assert ex.calls == [("get_group_list", {}, "bot-1")]
    kinds = [e["kind"] for e in svc.audit.entries]
    assert kinds == ["action.executing", "action.executed"]
    assert svc.audit.verify()["ok"] is True
    assert saves  # 每一步都落盘


def test_unknown_action_and_invalid_params_are_denied_with_audit():
    svc, _ = _svc()
    res = run(svc.request("drop_database", {}, ADMIN))
    assert res["status"] == "denied" and "未注册" in res["error"]

    res2 = run(svc.request("get_group_info", {"group_id": ""}, ADMIN))
    assert res2["status"] == "error" and "group_id" in res2["error"]

    kinds = [e["kind"] for e in svc.audit.entries]
    assert kinds == ["action.denied", "action.invalid"]
    assert svc.audit.verify()["ok"] is True


def test_stranger_agent_cannot_run_l1():
    ex = RecordingExecutor()
    svc, _ = _svc(ex)
    res = run(svc.request("send_message", {"target_type": "group", "target_id": "1", "message": "hi"}, STRANGER_AGENT))
    assert res["status"] == "denied"
    assert ex.calls == []
    denied = svc.audit.entries[-1]
    assert denied["kind"] == "action.denied"
    assert "T0" in json.loads(denied["payload"])["reason"]


def test_agent_t1_allowlist_allows_and_drops_unknown_params():
    ex = RecordingExecutor()
    svc, _ = _svc(ex)
    res = run(svc.request("send_message", {
        "target_type": "group", "target_id": "1", "message": "hi", "secret_extra": "x",
    }, AGENT, "bot-9"))
    assert res["status"] == "executed"
    assert res["dropped_params"] == ["secret_extra"]
    assert ex.calls == [("send_message", {"target_type": "group", "target_id": "1", "message": "hi"}, "bot-9")]


def test_l2_creates_approval_and_executes_exactly_once():
    ex = RecordingExecutor(result={"kicked": True})
    clock = FakeClock()
    svc, saves = _svc(ex, clock)
    params = {"group_id": "123456", "user_id": "20002"}

    res = run(svc.request("kick_member", params, AGENT, "bot-1"))
    assert res["status"] == "pending_approval"
    assert res["risk"] == 2 and res["risk_label"] == "破坏性"
    assert res["expires_in_s"] == 300
    ap_id = res["approval_id"]
    assert ex.calls == []  # 未执行

    pending = run(svc.pending())
    assert [p["id"] for p in pending] == [ap_id]
    assert pending[0]["action"] == "kick_member"

    out = run(svc.approve(ap_id, "admin:1"))
    assert out["status"] == "executed" and out["result"] == {"kicked": True}
    assert ex.calls == [("kick_member", params, "bot-1")]

    # 同一审批单不能再次执行
    again = run(svc.approve(ap_id, "admin:1"))
    assert again["status"] == "error" and "已处理" in again["error"]
    assert len(ex.calls) == 1

    assert run(svc.pending()) == []
    kinds = [e["kind"] for e in svc.audit.entries]
    assert kinds == [
        "action.pending_approval", "approval.approved", "action.executing", "action.executed",
    ]
    assert svc.audit.verify()["ok"] is True
    assert len(saves) >= 5


def test_admin_direct_l2_also_needs_two_steps():
    ex = RecordingExecutor()
    svc, _ = _svc(ex)
    first = run(svc.request("leave_group", {"group_id": "123"}, ADMIN, "bot-1"))
    assert first["status"] == "pending_approval"
    assert ex.calls == []
    second = run(svc.approve(first["approval_id"], "admin:1"))
    assert second["status"] == "executed"
    assert ex.calls == [("leave_group", {"group_id": "123"}, "bot-1")]


def test_l2_denied_when_switch_off():
    ex = RecordingExecutor()
    svc, _ = _svc(ex, policy=Policy(deployment_tier=3, allow_tier3=True,
                                     authorized_qq=frozenset({"10001"}), l2_enabled=False))
    res = run(svc.request("kick_member", {"group_id": "1", "user_id": "2"}, ADMIN))
    assert res["status"] == "denied" and "l2_enabled" in res["error"]
    assert ex.calls == []


def test_deny_flow_blocks_execution():
    ex = RecordingExecutor()
    svc, _ = _svc(ex)
    p = run(svc.request("kick_member", {"group_id": "1", "user_id": "2"}, ADMIN))
    d = run(svc.deny(p["approval_id"], "admin:1", "误操作"))
    assert d["status"] == "denied"
    assert svc.approvals[p["approval_id"]]["reason"] == "误操作"
    after = run(svc.approve(p["approval_id"], "admin:1"))
    assert after["status"] == "error"
    assert ex.calls == []
    assert [e["kind"] for e in svc.audit.entries][-1] == "approval.denied"
    assert svc.audit.verify()["ok"] is True


def test_expired_approval_cannot_execute_and_pending_marks_it():
    ex = RecordingExecutor()
    clock = FakeClock()
    svc, _ = _svc(ex, clock)
    p = run(svc.request("kick_member", {"group_id": "1", "user_id": "2"}, ADMIN))
    clock.advance(301)
    out = run(svc.approve(p["approval_id"], "admin:1"))
    assert out["status"] == "error" and "过期" in out["error"]
    assert ex.calls == []
    assert svc.approvals[p["approval_id"]]["status"] == "expired"
    assert svc.audit.entries[-1]["kind"] == "approval.expired"

    p2 = run(svc.request("kick_member", {"group_id": "1", "user_id": "3"}, ADMIN))
    clock.advance(400)
    assert run(svc.pending()) == []
    assert svc.approvals[p2["approval_id"]]["status"] == "expired"
    assert svc.audit.verify()["ok"] is True


def test_tampered_stored_params_are_detected():
    ex = RecordingExecutor()
    svc, _ = _svc(ex)
    p = run(svc.request("kick_member", {"group_id": "1", "user_id": "2"}, ADMIN))
    ap_id = p["approval_id"]
    # 模拟有人直接改存储：把被踢的人换掉，摘要对不上
    svc.approvals[ap_id]["params"]["user_id"] = "99999"
    assert params_digest(svc.approvals[ap_id]["params"]) != svc.approvals[ap_id]["params_digest"]
    out = run(svc.approve(ap_id, "admin:1"))
    assert out["status"] == "error" and "摘要" in out["error"]
    assert ex.calls == []
    assert svc.approvals[ap_id]["status"] == "failed"
    assert svc.audit.entries[-1]["kind"] == "approval.tampered"


def test_executor_failure_is_recorded_and_approval_fails():
    ex = RecordingExecutor(fail=RuntimeError("适配器超时"))
    svc, _ = _svc(ex)
    # L0 直接失败
    r0 = run(svc.request("get_group_list", {}, ADMIN))
    assert r0["status"] == "failed" and "适配器超时" in r0["error"]
    assert svc.audit.entries[-1]["kind"] == "action.failed"

    # L2 审批后执行失败：审批单标为 failed，不能重试
    p = run(svc.request("kick_member", {"group_id": "1", "user_id": "2"}, ADMIN))
    out = run(svc.approve(p["approval_id"], "admin:1"))
    assert out["status"] == "failed" and "适配器超时" in out["error"]
    assert svc.approvals[p["approval_id"]]["status"] == "failed"
    retry = run(svc.approve(p["approval_id"], "admin:1"))
    assert retry["status"] == "error"
    assert len(ex.calls) == 2
    assert svc.audit.verify()["ok"] is True


def test_approve_uses_fallback_bot_uuid_when_record_has_none():
    ex = RecordingExecutor()
    svc, _ = _svc(ex)
    p = run(svc.request("kick_member", {"group_id": "1", "user_id": "2"}, ADMIN, ""))
    out = run(svc.approve(p["approval_id"], "admin:1", bot_uuid_fallback="bot-fallback"))
    assert out["status"] == "executed"
    assert ex.calls == [("kick_member", {"group_id": "1", "user_id": "2"}, "bot-fallback")]


def test_secrets_in_audit_are_masked_but_executor_gets_real_params():
    ex = RecordingExecutor()
    svc, _ = _svc(ex, policy=Policy(deployment_tier=2, authorized_qq=frozenset({"10001"})))
    res = run(svc.request("send_message", {
        "target_type": "group", "target_id": "1", "message": "我的 key 是 sk-abcdef1234567890abcd",
    }, AGENT, "bot-1"))
    assert res["status"] == "executed"
    # 执行器拿到原文
    assert "sk-abcdef1234567890abcd" in ex.calls[0][1]["message"]
    # 审计里已打码
    executing = json.loads(svc.audit.entries[0]["payload"])
    assert "sk-abcdef1234567890abcd" not in json.dumps(executing, ensure_ascii=False)
    assert "***" in executing["params"]["message"]


def test_state_roundtrip_preserves_approvals_and_chain():
    ex = RecordingExecutor()
    clock = FakeClock()
    svc, _ = _svc(ex, clock)
    run(svc.request("get_status", {}, ADMIN, "bot-1"))
    pending = run(svc.request("kick_member", {"group_id": "1", "user_id": "2"}, ADMIN, "bot-1"))
    run(svc.request("get_group_list", {}, ADMIN, "bot-1"))

    exported = json.loads(json.dumps(svc.export_state(), ensure_ascii=False, default=str))
    ex2 = RecordingExecutor(result={"resumed": True})
    svc2, _ = _svc(ex2, clock)
    svc2.import_state(exported)
    assert svc2.audit.verify()["ok"] is True
    assert len(svc2.audit) == 5
    assert [p["id"] for p in run(svc2.pending())] == [pending["approval_id"]]

    out = run(svc2.approve(pending["approval_id"], "admin:1"))
    assert out["status"] == "executed" and out["result"] == {"resumed": True}
    assert svc2.audit.verify()["ok"] is True
    assert len(svc2.audit) == 8
    # 新链的条目 id 继续递增，不与恢复前冲突
    assert [e["id"] for e in svc2.audit.entries] == list(range(1, 9))


def test_approval_ids_unique_and_pruning_keeps_pending():
    ex = RecordingExecutor()
    clock = FakeClock()
    svc, _ = _svc(ex, clock, max_approvals=10)
    ids = []
    for i in range(14):
        p = run(svc.request("kick_member", {"group_id": "1", "user_id": str(i)}, ADMIN))
        ids.append(p["approval_id"])
        # 让部分完成
        if i % 2 == 0:
            run(svc.approve(p["approval_id"], "admin:1"))
    assert len(set(ids)) == 14
    assert len(svc.approvals) <= 10
    # 还处于 pending 的记录一条都不能被清掉
    pending_ids = [ids[i] for i in range(14) if i % 2 == 1]
    assert all(pid in svc.approvals and svc.approvals[pid]["status"] == "pending" for pid in pending_ids)
    executed_kept = [ap for ap in svc.approvals.values() if ap["status"] == "executed"]
    assert len(executed_kept) <= 3
    assert svc.audit.verify()["ok"] is True


def test_approve_unknown_id_is_error():
    svc, _ = _svc()
    assert run(svc.approve("nope", "admin:1"))["status"] == "error"
    assert run(svc.deny("nope", "admin:1"))["status"] == "error"