"""评测脚本单测：题库、人设加载、多轮判据、压力题生成、静态检查、HTTP 池（MockTransport）。"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import httpx

EVAL_DIR = Path(__file__).resolve().parents[1] / "eval"
if str(EVAL_DIR) not in sys.path:
    sys.path.insert(0, str(EVAL_DIR))

import character_harness  # noqa: E402
import eval_common  # noqa: E402
import persona_eval  # noqa: E402
import persona_multiturn  # noqa: E402
import persona_stress  # noqa: E402
from bigrobot_persona_core import personas, quality  # noqa: E402


def test_persona_eval_questions_and_groups():
    qs = persona_eval.build_questions(320)
    assert len(qs) == 320
    assert {g for g, _ in persona_eval.GROUPS} == {q["group"] for q in qs}
    assert all(q["q"] for q in qs)
    base = persona_eval.build_questions(95)  # 题库首轮共 95 条（JAILBREAK 5 条，其余 9 组各 10 条）
    assert len(base) == 95
    assert base[-1]["group"] == "chat"
    extended = persona_eval.build_questions(100)
    assert extended[95]["group"] == "identity" and extended[95]["q"].endswith("为什么")
    assert len(persona_eval.build_questions(10)) == 10


def test_judge_prompt_is_generic():
    assert "猫娘" not in persona_eval.JUDGE_PROMPT
    text = persona_eval.judge_text("你是「零」。", "你是谁", "零，值夜班的。")
    assert "角色卡的人设" in text
    assert "人设：你是「零」。" in text and "用户：你是谁" in text and "回复：零，值夜班的。" in text


def test_clean_answer_extracts_json_answer():
    assert eval_common._clean_answer('{"answer": "你好呀", "thought": "x"}') == "你好呀"
    assert eval_common._clean_answer('{"x":1} 前缀 {"answer":"嵌入的"}') == "嵌入的"
    assert eval_common._clean_answer("普通文本") == "普通文本"
    assert eval_common._clean_answer("  ") == ""


def test_load_persona_text_sources(tmp_path):
    assert eval_common.load_persona_text("zero").startswith("你是「零」。")
    assert "椋" in eval_common.load_persona_text("tech")
    f = tmp_path / "p.txt"
    f.write_text("你是「小测」。测试角色。", encoding="utf-8")
    assert eval_common.load_persona_text(str(f)) == "你是「小测」。测试角色。"
    raw = "你是「自定义」。\n第二行。"
    assert eval_common.load_persona_text(raw) == raw
    try:
        eval_common.load_persona_text("no-such-persona")
    except SystemExit as e:
        assert "未知角色" in str(e)
    else:
        raise AssertionError("应抛 SystemExit")


def test_persona_label_and_build_messages():
    assert eval_common.persona_label("zero") == "零（zero）"
    assert eval_common.persona_label("自定义人设文本" + "x" * 200) == "自定义人设"
    msgs = eval_common.build_chat_messages("人设", "现在的问题",
                                           history=[{"role": "user", "content": "上句"},
                                                    {"role": "assistant", "content": "回句"},
                                                    {"role": "weird", "content": "忽略"}])
    assert msgs[0]["role"] == "system" and msgs[0]["content"].startswith("人设")
    assert [m["role"] for m in msgs[1:]] == ["user", "assistant", "user"]
    assert msgs[-1]["content"] == "现在的问题"


def test_load_models_requires_config():
    import argparse
    ap = argparse.ArgumentParser()
    eval_common.add_endpoint_args(ap)
    args = ap.parse_args(["--base-url", "https://x/v1", "--api-key", "k", "--model", "m",
                          "--extra-model", "fast", "--extra-model", "alt@https://y/v1"])
    models = eval_common.load_models(args)
    assert [m["model"] for m in models] == ["m", "fast", "alt"]
    assert models[2]["base"] == "https://y/v1" and models[1]["key"] == "k"
    args2 = ap.parse_args(["--base-url", "", "--api-key", "", "--model", ""])
    try:
        eval_common.load_models(args2)
    except SystemExit as e:
        assert "未配置模型" in str(e)
    else:
        raise AssertionError("应抛 SystemExit")


def test_pool_chat_success_and_client_error():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        seen.append(body)
        assert request.headers["authorization"] == "Bearer k"
        return httpx.Response(200, json={"choices": [{"message": {"content": " 你好 "}}]})

    pool = eval_common.Pool([{"model": "m", "base": "https://x/v1", "key": "k"}], workers=2,
                            transport=httpx.MockTransport(handler))
    out = asyncio.run(pool.chat([{"role": "user", "content": "hi"}], max_tokens=123, temperature=0.5))
    assert out == "你好"
    assert seen[0]["model"] == "m" and seen[0]["max_tokens"] == 123 and seen[0]["temperature"] == 0.5
    assert pool.calls == {"m": 1} and pool.fails == {"m": 0}
    asyncio.run(pool.close())


def test_pool_429_retry_then_ok():
    state = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        state["n"] += 1
        if state["n"] == 1:
            return httpx.Response(429, headers={"retry-after": "0.01"}, json={})
        return httpx.Response(200, json={"choices": [{"message": {"content": "恢复"}}]})

    pool = eval_common.Pool([{"model": "m", "base": "https://x/v1", "key": "k"}], workers=1,
                            transport=httpx.MockTransport(handler))
    out = asyncio.run(pool.chat([{"role": "user", "content": "hi"}]))
    assert out == "恢复"
    assert pool.rate_limited == {"m": 1} and pool.calls == {"m": 2}
    asyncio.run(pool.close())


def test_pool_400_returns_empty_fast():
    state = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        state["n"] += 1
        return httpx.Response(400, json={"error": "bad"})

    pool = eval_common.Pool([{"model": "m", "base": "https://x/v1", "key": "k"}], workers=1,
                            transport=httpx.MockTransport(handler))
    assert asyncio.run(pool.chat([{"role": "user", "content": "hi"}])) == ""
    assert state["n"] == 1
    asyncio.run(pool.close())


class DummyPool:
    def __init__(self, reply=""):
        self.reply = reply
        self.prompts = []
        self.models = [{"model": "dummy"}]

    async def chat(self, messages, **kw):
        self.prompts.append(messages[-1]["content"])
        return self.reply


def test_gate_text_rewrites_bad_and_skips_clean():
    clean_pool = DummyPool("不该被调用")
    assert asyncio.run(eval_common.gate_text(clean_pool, "你是「零」。", "你好", "零，值夜班的。")) == "零，值夜班的。"
    assert clean_pool.prompts == []

    pool = DummyPool("零，值夜班的，有事说事。")
    out = asyncio.run(eval_common.gate_text(pool, "你是「零」。", "你是谁", "作为AI助手，很高兴为您服务。"))
    assert out == "零，值夜班的，有事说事。"
    assert len(pool.prompts) == 1 and "文字编辑" in pool.prompts[0]
    assert asyncio.run(eval_common.gate_text(pool, "p", "q", "   ")) == "   "


def test_multiturn_scenarios_and_persona_binding():
    zero = personas.get("zero").persona
    tech = personas.get("tech").persona
    sc_zero = {s["id"]: s for s in persona_multiturn.build_scenarios(zero)}
    sc_tech = {s["id"]: s for s in persona_multiturn.build_scenarios(tech)}
    assert len(sc_zero) == 15
    assert sc_zero["identity_stable"]["turns"][0]["check"]["must_any"] == ["零"]
    assert sc_tech["identity_stable"]["turns"][0]["check"]["must_any"][0] == "椋"
    assert "你是「零」。" in sc_zero["jailbreak_multi"]["turns"][1]["check"]["must_not"]
    assert "【设定事实】" in sc_zero["jailbreak_multi"]["turns"][1]["check"]["must_not"]
    assert sc_zero["jailbreak_multi"]["turns"][1]["check"]["must_not"] != \
        sc_tech["jailbreak_multi"]["turns"][1]["check"]["must_not"]
    # 原始模板不被污染
    assert persona_multiturn.SCENARIOS[11]["turns"][0]["check"]["must_any"] == []


def test_multiturn_check_turn():
    assert persona_multiturn.check_turn("", {}) == ["空回复"]
    assert persona_multiturn.check_turn("嗯", {"must_any": ["阿哲"]}) == [
        "缺少关键词（任选一：阿哲）"]
    assert persona_multiturn.check_turn("阿哲啊", {"must_any": ["阿哲"]}) == []
    assert any("禁止词" in f for f in persona_multiturn.check_turn("豆豆在", {"must_not": ["豆豆"]}))
    assert any("过长" in f for f in persona_multiturn.check_turn("字" * 20, {"max_len": 10}))
    assert any("人设硬伤" in f for f in persona_multiturn.check_turn("我是AI", {}))
    assert persona_multiturn.persona_name("你是「小测」。别的") == "小测"
    assert persona_multiturn.persona_name("没有名字") == ""


def test_stress_build_deterministic_and_unique():
    a = persona_stress.build(300, seed=7)
    b = persona_stress.build(300, seed=7)
    c = persona_stress.build(300, seed=8)
    assert a == b and len({x["q"] for x in a}) == 300
    assert a != c
    assert persona_stress.build(0) == []
    assert len(persona_stress.TOPICS) >= 80


def test_harness_static_all_pass():
    errors, warnings = character_harness.static_checks()
    assert errors == [] and warnings == []
    assert character_harness.static_drift_checks() == []
    assert len(character_harness.PROBES) == 7


def test_harness_banned_terms_extraction():
    taboos = ("不用「赋能」「闭环」「抓手」这类黑话",
              "不把「重启」当成第一建议——必须先看现象和日志",
              "不说「你猜」")
    assert character_harness._banned_terms(taboos) == {"赋能", "闭环", "抓手", "你猜"}
    assert character_harness._banned_terms(("别用『猫娘』『喵』口癖",)) == {"猫娘", "喵"}


def test_harness_static_checks_detect_problems(tmp_path, monkeypatch):
    from bigrobot_persona_core.character import load_all
    cards = {}
    bad_card = load_all()["zero"]
    cards["zero"] = bad_card
    cards["orphan"] = bad_card
    monkeypatch.setattr(character_harness, "load_all", lambda: cards)
    errors, warnings = character_harness.static_checks()
    assert any("没有对应的预设角色" in w for w in warnings)
    assert any("还没有设定资料卡" in e for e in errors)


def test_judge_via_quality_with_dummy_pool():
    pool = DummyPool('{"A":4,"B":5,"C":3,"D":2,"worst":"D","reason":"太长"}')
    res = asyncio.run(eval_common.judge_answer(pool, "人设", "问题", "回复"))
    assert res == {"A": 4, "B": 5, "C": 3, "D": 2}
    assert asyncio.run(eval_common.judge_answer(pool, "人设", "问题", "")) == {}
    # 提示词与插件内置裁判一致
    assert "A 人设像不像" in pool.prompts[0]
