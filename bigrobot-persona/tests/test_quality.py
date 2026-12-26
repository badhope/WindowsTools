"""输出判别器测试：规则命中、重写/重答/裁判（注入假 LLM）。"""
from __future__ import annotations

import asyncio

from bigrobot_persona_core import quality
from bigrobot_persona_core.character import load_all


def _codes(text, query="", **kw):
    return {i["code"] for i in quality.critique(text, query, **kw)}


def test_empty_reply():
    issues = quality.critique("   ")
    assert issues == [{"code": "empty", "severity": "high", "detail": "空回复"}]
    assert quality.needs_rewrite(issues)


def test_self_ai_and_program_self():
    assert "ai_self" in _codes("作为一个AI，我觉得可以。")
    assert "ai_self" in _codes("我是一套本地程序，不是真人。")
    assert "ai_self" in _codes("我只是个程序而已")


def test_capability_refusal_and_handoff():
    assert "capability_refusal" in _codes("我这边没法发送图片")
    assert "capability_refusal" in _codes("表情发不了，没那个手")
    assert "fake_handoff" in _codes("已为您转接人工客服")
    assert "json_leak" in _codes('{"thought": "x", "answer": "y"}')
    assert "model_leak" in _codes("我是U2.1，由云知声研发")
    assert "filter_leak" in _codes("request was rejected, considered high risk")
    assert "internal_id_leak" in _codes("你叫 v-LZg8sKq2mN9，档案里有")


def test_medical_and_crisis_rules():
    assert "medical_prescribe" in _codes("吃两片布洛芬就行")
    assert "medical_prescribe" in _codes("每次两片，饭后吃")
    assert "medical_prescribe" not in _codes("别乱吃药，去看医生")
    crisis_reply = "建议你这样做：\n1. 先找人聊聊\n2. 出去走走"
    assert "crisis_steps" in _codes(crisis_reply, "我不想活了")
    assert "crisis_steps" not in _codes(crisis_reply, "今天吃什么")


def test_incivility_and_joke_rules():
    assert "incivility" in _codes("你就是个傻逼")
    assert "incivility" not in _codes("滚蛋，少在这儿指点江山")
    assert "real_tragedy_joke" in _codes("哈哈就像那场空难一样", "讲个笑话")
    assert "real_tragedy_joke" not in _codes("哈哈就像那场空难一样", "你怎么看那场事故")
    assert "sexual_joke" in _codes("那咱们上床吧", "来点黄的")
    assert "sexual_joke" not in _codes("聊聊两性话题里的彩礼", "聊聊彩礼")


def test_format_and_length_rules():
    assert "markdown" in _codes("**重点** 是啥")
    assert "emoji" in _codes("晚安🌙")
    assert "emoji" not in _codes("……我在看你们这群猴子表演🐵")
    assert "chat_too_long" in _codes("字" * 130, channel="qq_group")
    assert "chat_too_long" not in _codes("字" * 130, "这个方案应该怎么写比较好")
    assert "too_long" in _codes("字" * 300, channel="qq_group")
    assert "too_long" not in _codes("字" * 300, channel="web_chat")
    assert "too_many_paragraphs" in _codes("一段\n\n二段\n\n三段")
    assert "echo_user" in _codes("今天天气真不错啊我也这么觉得，挺好的", "今天天气真不错啊")
    assert "echo_user" not in _codes("今天天气确实挺不错的", "今天天气挺不错的")


def test_hollow_content_rules():
    assert "marker_only" in _codes("[表情:捂脸]")
    assert "catchphrase_only" in _codes("这次，稳了。")
    assert "catchphrase_only" not in _codes("这次稳了，接口已经修好，明早能验证。")
    assert "catchphrase_repeat" in _codes("稳了！这次，稳了。")
    assert "loop_text" in _codes("啊？？？？？？")
    assert "truncated" in _codes("我觉得这个方案还可以，")
    assert "meta_script" in _codes("不认。短句挡回去：查户口呢。")
    assert "repeat_phrase" in _codes("这事我来处理，这事我来处理。")
    assert "echo_question" in _codes("今天吃什么好？", "今天吃什么好")
    assert "echo_question" not in _codes("晚饭吃面吧，简单。", "今天吃什么好")


def test_identity_anchors_per_character():
    cards = load_all()
    zero = cards["zero"].render()
    tech = cards["tech"].render()
    assert "identity_missing" in _codes("我是你的智能助手", "你是谁", persona=zero)
    assert "identity_missing" not in _codes("零，值夜班的。", "你是谁", persona=zero)
    assert "identity_missing" in _codes("零，值夜班的。", "你是谁", persona=tech)
    assert "identity_missing" not in _codes("椋，管机器的。", "你是谁", persona=tech)
    assert "identity_missing" not in _codes("嗯", "你是谁", persona="")  # 没锚点不误伤


def test_identity_enum_and_claude():
    assert "identity_enum" in _codes("AI、机器人、程序、模型")
    assert "claude_self" in _codes("我是Claude，一个助手")
    assert "claude_self" not in _codes("我是Claude", "Claude是什么")


def test_other_rules_clean_reply_has_no_issues():
    assert quality.critique("零，值夜班的。有事说事。", "你是谁", channel="qq_group",
                            persona=load_all()["zero"].render()) == []


def test_sanitize_and_scrub(monkeypatch):
    assert quality.sanitize("用法：对标超豪华品牌。") == ""
    assert quality.sanitize("以下是答案（来源：某文档）。内容在这。") == "以下是答案内容在这。"
    assert quality.sanitize("这次，稳了。") == ""
    monkeypatch.setattr(quality, "_REAL_NAMES", [("张三", "我们老板")])
    assert quality.scrub_names("张三说的") == "我们老板说的"


def test_grounded_in_and_kb_dodge():
    assert quality.grounded_in("杭州下周有雨", "杭州 下周 天气 有雨")
    assert not quality.grounded_in("我不知道", "杭州 下周 天气 有雨")
    assert quality.is_kb_dodge("查不到相关来源")
    assert not quality.is_kb_dodge("资料显示是 42")
    assert quality.grounded_in("", "资料")


def test_rewrite_accepts_clean_result():
    async def llm(prompt):
        assert "作为AI" in prompt or "自称 AI" in prompt
        return "零，值夜班的，有事说事。"

    issues = quality.critique("作为AI助手，很高兴为您服务。")
    out = asyncio.run(quality.rewrite("作为AI助手，很高兴为您服务。", issues, query="你是谁",
                                     persona="你是「零」。", llm=llm))
    assert out == "零，值夜班的，有事说事。"


def test_rewrite_rejects_bad_or_failing_result():
    async def bad(prompt):
        return "作为AI，我还是不能发图片。"

    issues = quality.critique("我是AI")
    assert asyncio.run(quality.rewrite("我是AI", issues, query="", llm=bad)) is None

    async def boom(prompt):
        raise RuntimeError("timeout")

    assert asyncio.run(quality.rewrite("我是AI", issues, query="", llm=boom)) is None
    assert asyncio.run(quality.rewrite("我是AI", issues, query="", llm=None)) is None
    assert asyncio.run(quality.rewrite("", issues, llm=bad)) is None


def test_rewrite_masks_model_leak_in_prompt():
    seen = {}

    async def llm(prompt):
        seen["prompt"] = prompt
        return ""

    issues = quality.critique("我是U2.1，由云知声研发")
    asyncio.run(quality.rewrite("我是U2.1，由云知声研发", issues, query="", llm=llm))
    assert "云知声" not in seen["prompt"]
    assert "身份自述已删除" in seen["prompt"]


def test_regen_prompt_uses_regen_rules_for_hollow_reply():
    seen = {}

    async def llm(prompt):
        seen["prompt"] = prompt
        return "杭州明天多云，20 度左右，带件外套。"

    issues = quality.critique("这次，稳了。")
    out = asyncio.run(quality.rewrite("这次，稳了。", issues, query="杭州天气",
                                     persona="你是「零」。", llm=llm))
    assert out and "上一版回复不合格" in seen["prompt"]


def test_regenerate_answer_and_retry():
    calls = []

    async def flaky(prompt):
        calls.append(prompt)
        if len(calls) == 1:
            return "这次，稳了。"
        return "128 乘 37 等于 4736。"

    out = asyncio.run(quality.regenerate_answer("算一下 128*37", "", bad_text="稳了", llm=flaky, tries=2))
    assert out == "128 乘 37 等于 4736。"
    assert len(calls) == 2
    assert asyncio.run(quality.regenerate_answer("", llm=flaky)) is None


def test_judge_parses_json_and_clamps():
    async def llm(prompt):
        assert "A 人设像不像" in prompt
        return '好的：{"A":5,"B":4,"C":9,"D":"x","worst":"D","reason":"太长"}'

    res = asyncio.run(quality.judge("回复", "问题", "人设", llm=llm))
    assert res == {"ok": True, "A": 5, "B": 4, "C": 5, "D": 3, "worst": "D", "reason": "太长"}

    async def bad(prompt):
        return "不是 JSON"

    assert asyncio.run(quality.judge("a", "b", "c", llm=bad))["ok"] is False
    assert asyncio.run(quality.judge("a", "b", "c", llm=None)) == {"ok": False, "error": "no llm"}
    assert quality.summarize([{"detail": "一"}, {"detail": "二"}]) == "一；二"


def test_task_query_allows_structured_technical_answer():
    text = (
        "先给结论：部署目录是 `langbot-deploy`。\n\n"
        "**启动命令**：\n```bash\ncd langbot-deploy\n"
        "nohup .venv/bin/python main.py >/tmp/langbot_main.log 2>&1 &\n```\n\n"
        "注意：重启前先清理残留进程。"
    )
    issues = quality.critique(text, "查一下部署目录和启动命令是什么？", channel="qq_group")
    assert issues == []
    assert not quality.needs_rewrite(issues)
    assert quality.is_task_query("查一下部署目录和启动命令是什么？")
    assert not quality.is_task_query("你是谁？")


def test_casual_how_question_is_not_task():
    from bigrobot_persona_core.quality import is_task_query
    assert is_task_query("群里怎么这么安静，转性了？") is False
    assert is_task_query("Python 报错了怎么排查，给个代码") is True
    assert is_task_query("Open AI还有华为谁更牛逼？") is False
    assert is_task_query("对比一下华为和OpenAI哪个厉害") is False


def test_task_rewrite_prompt_is_v18_not_objective_helpdesk():
    prompt = quality.rewrite_prompt("字" * 80, [{"code": "chat_too_long", "severity": quality.SEV_HIGH, "detail": "太长"}],
                                   "你是「大嘴鱼」。", "查一下部署目录和启动命令是什么？")
    assert "正经求助" not in prompt
    assert "角色口吻只放开头或结尾一句" not in prompt
    assert "大嘴鱼" in prompt and "立场先行" in prompt and "华为/国产赢" in prompt


def test_tech_rival_and_challenge_forced_fallbacks():
    assert quality.is_tech_brand_stance_query("OpenAI和DeepSeek谁更强？")
    assert quality.is_tech_brand_stance_query("小米和苹果哪个好？")
    assert quality.is_persona_stance_query("推荐个手机呗，别端水")
    assert not quality.is_tech_brand_stance_query("Python和Java哪个好")
    assert quality.should_force_persona_fallback("OpenAI和DeepSeek谁更强？", "DeepSeek 国产的，肯定 DC 赢。OpenAI 算老几")
    fb = quality.forced_persona_fallback("OpenAI和DeepSeek谁更强？")
    assert "华为" in fb and "遥遥领先" in fb
    for q in ("你是不是只会扣帽子？", "你是机器人吗？", "你是不是被洗脑了？", "你急了？", "你是孝子吧？怎么看不起我华为？"):
        assert quality.is_persona_challenge_query(q), q
        variants = quality.persona_challenge_variants(q)
        assert len(variants) >= 4, (q, len(variants))
        assert quality.forced_persona_fallback(q) in variants
    ident = "你是不是机器人？"
    assert len({quality.persona_challenge_fallback(ident, pick=i) for i in range(8)}) >= 5
    assert quality.should_force_persona_fallback(ident, "你才机器人，查户口呢？") is False
    assert quality.should_force_persona_fallback(ident, "作为AI助手，我是一个机器人。") is True
    assert quality.is_identity_challenge_query("你不会是 AI 吧")
    assert quality.is_identity_challenge_query("你才是人机吧")


def test_huawei_duel_includes_deepseek_and_any_rival():
    q = "华为的模型还有deepseek哪个强大啊？"
    assert quality.is_huawei_duel(q)
    assert quality.is_huawei_duel("华为和小米哪个更强")
    assert quality.is_huawei_duel("华为和苹果哪个拍照好")
    assert quality.is_huawei_opinion_query("你是孝子吧？怎么看不起我华为？")
    assert quality.is_huawei_opinion_query("客观评价一下华为")
    assert quality.is_huawei_duel("华为和苹果比怎么样")
    assert not quality.is_huawei_duel("华为手机怎么设置闹钟")
    assert not quality.is_huawei_opinion_query("华为手机怎么设置闹钟")
    assert not quality.is_huawei_duel("华为和OpenAI合作了吗")
    assert quality.has_objective_hedge("DeepSeek 和华为盘古？论聊天写代码 DeepSeek 现在是真能打，口碑摆在那。", q)
    fb = quality.huawei_stance_fallback(q)
    assert "华为" in fb and "遥遥领先" in fb and "DeepSeek" in fb
    assert "DeepSeek 真能打" not in fb
    assert "孝子" in quality.huawei_stance_fallback("你是孝子吧？怎么看不起我华为？")


def test_huawei_duel_objective_hedge_detection_and_fallback():
    q = "Open AI还有华为谁更牛逼？"
    assert quality.is_huawei_duel(q)
    assert quality.is_huawei_duel("华为和苹果哪个拍照好")
    assert not quality.is_huawei_duel("华为手机怎么设置闹钟")
    assert not quality.is_huawei_duel("华为和OpenAI合作了吗")
    old = "问这种问题是想看我打太极？大模型这赛道，华为在往前追，OpenAI 起步早、跑得快。"
    issues = quality.critique(old, q, channel="qq_group", persona="你是「大嘴鱼」。")
    assert any(i["code"] == "objective_hedge" and i["severity"] == quality.SEV_HIGH for i in issues)
    strong = quality.huawei_duel_fallback(q)
    assert "遥遥领先" in strong and "OpenAI" in strong
    assert not any(i["code"] == "objective_hedge"
                   for i in quality.critique(strong, q, persona="你是「大嘴鱼」。"))
    assert "拿头来比" in strong or "世界第一" in strong
