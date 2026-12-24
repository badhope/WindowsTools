"""多版择优与角色能力边界测试。"""
from __future__ import annotations

from bigrobot_persona_core import ensemble, persona_caps


def test_score_prefers_clean_answers():
    good = ensemble.score_answer("接口问题出在超时设置，改成 30 秒就行。", "接口怎么办")
    bad = ensemble.score_answer("作为AI，我这边没法帮你处理这个问题哦，希望对你有帮助。", "接口怎么办")
    assert good > bad
    assert ensemble.score_answer("") == -100.0
    assert ensemble.score_answer("我这就来") < ensemble.score_answer("我看看")


def test_choose_best_and_all_empty():
    cands = [{"answer": "作为AI，我不能发图片"},
             {"answer": "图我已经发群里了，你看下那张红的。"}]
    idx, scores = ensemble.choose(cands, "发个图")
    assert idx == 1 and len(scores) == 2
    assert ensemble.choose([], "q") == (-1, [])
    assert ensemble.choose([{"answer": ""}], "q")[0] == -1


def test_choose_respects_persona_anchor():
    cands = [{"answer": "我是你的智能助手"},
             {"answer": "椋，管机器的。先看日志。"}]
    persona = "你是「椋」。运维工程师，先看日志再猜原因。"
    idx, _ = ensemble.choose(cands, "你是谁", persona=persona)
    assert idx == 1


def test_caps_normalize_and_defaults():
    raw = {
        "Tech": {"tools": {"mode": "allow", "ids": ["web_search"]}},
        "tech": {"tools": ["a", "b", "a", " "], "skills": {"mode": "ALL"}, "bad": {}},
        "bad id!": {"tools": []},
    }
    items = persona_caps.normalize_items(raw)
    assert set(items) == {"tech"}
    assert items["tech"]["tools"] == {"mode": "allow", "ids": ["a", "b"]}
    assert items["tech"]["skills"]["mode"] == "all"
    assert items["tech"]["mcp"] == {"mode": "all", "ids": []}
    assert persona_caps.normalize_items(None) == {}
    assert persona_caps.normalize_items("x") == {}


def test_caps_allowed_checks():
    cfg = {"persona_caps": {"items": {"tech": {
        "tools": {"mode": "allow", "ids": ["web_search"]},
        "mcp": {"mode": "all"},
    }}}}
    assert persona_caps.allowed(cfg, "tech", "tools") == {"web_search"}
    assert persona_caps.allowed(cfg, "tech", "mcp") is None
    assert persona_caps.allowed(cfg, "zero", "tools") is None
    assert persona_caps.allowed(cfg, "tech", "nope") is None
    assert persona_caps.allowed(cfg, "", "tools") is None
    assert persona_caps.tool_allowed(cfg, "tech", "web_search")
    assert not persona_caps.tool_allowed(cfg, "tech", "shell")
    assert persona_caps.tool_allowed(cfg, "zero", "anything")
    assert persona_caps.skill_allowed(cfg, "tech", "anything")
    assert persona_caps.mcp_allowed(cfg, "tech", "srv")
    assert persona_caps.extension_allowed(cfg, "tech", "ext")
    assert not persona_caps.source_allowed(cfg, "tech", {"extension": "ext"}) is False
    cfg2 = {"persona_caps": {"items": {"tech": {"extensions": {"mode": "allow", "ids": ["ok"]},
                                                "mcp": {"mode": "allow", "ids": ["m1"]}}}}}
    assert persona_caps.source_allowed(cfg2, "tech", {"extension": "ok", "server": "m1"})
    assert not persona_caps.source_allowed(cfg2, "tech", {"extension": "bad"})
    assert not persona_caps.source_allowed(cfg2, "tech", {"server": "m2"})
    assert persona_caps.source_allowed(cfg2, "zero", {"extension": "bad"})


def test_caps_accept_direct_items_dict():
    cfg = {"items": {"warm": {"tools": {"mode": "allow", "ids": ["x"]}}}}
    assert persona_caps.tool_allowed(cfg, "warm", "x")
    assert persona_caps.items({"persona_caps": "oops"}) == {}
