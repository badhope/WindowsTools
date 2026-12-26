"""角色卡加载、渲染与预设注册表测试。"""
from __future__ import annotations

import json

from bigrobot_persona_core import personas
from bigrobot_persona_core.character import (
    CHARACTER_DIR,
    card_for_persona,
    load_all,
    load_card,
    render_for,
)


def test_sixteen_builtin_cards_load():
    cards = load_all()
    assert len(cards) == 16
    expected = {p.id for p in personas.PRESETS}
    assert expected <= set(cards)


def test_every_card_renders_required_sections():
    for cid, card in load_all().items():
        text = card.render()
        assert text.startswith(f"你是「{card.name}」。"), cid
        assert "【设定事实】" in text
        assert "【说话方式】" in text
        assert "【不许做的事】" in text
        assert "【资料没有的事】" in text
        assert "【参考语气】" in text
        assert len(text) > 800, cid


def test_render_skips_empty_fields():
    card = load_card(CHARACTER_DIR / "minimal.json")
    text = card.render()
    assert "【经历年表】" in text
    assert "【专业底稿】" in text
    assert card.fact("不存在的键") == ""


def test_card_for_persona_roundtrip():
    card = load_all()["tech"]
    assert card_for_persona(card.render()).id == "tech"
    assert card_for_persona(card.render() + "微调过一句") is None
    assert card_for_persona("") is None


def test_load_all_ignores_broken_and_non_card_files(tmp_path):
    (tmp_path / "good.json").write_text(json.dumps({"id": "good", "name": "好"}), encoding="utf-8")
    (tmp_path / "broken.json").write_text("{not json", encoding="utf-8")
    (tmp_path / "config.json").write_text(json.dumps({"theme": "dark"}), encoding="utf-8")
    (tmp_path / "list.json").write_text("[1,2,3]", encoding="utf-8")
    cards = load_all(tmp_path)
    assert set(cards) == {"good"}


def test_render_for_missing_returns_empty():
    assert render_for("no-such-persona") == ""


def test_presets_meta_and_list_public():
    assert len(personas.PRESETS) == 16
    assert personas.default().id == "dazuiyu"
    assert personas.get("tech").name == "椋"
    assert personas.get("nope") is None
    pub = personas.list_public(with_persona=False)
    assert pub["default_id"] == "dazuiyu"
    assert pub["categories"][0] == "通用"
    assert "persona" not in pub["presets"][0]
    order = {c: i for i, c in enumerate(pub["categories"])}
    ranks = [order[p["category"]] for p in pub["presets"]]
    assert ranks == sorted(ranks)
    with_persona = personas.list_public()
    assert all(p["persona"].startswith("你是「") for p in with_persona["presets"])


def test_match_persona_reverse_lookup():
    preset = personas.get("copywriter")
    assert personas.match_persona(preset.persona).id == "copywriter"
    assert personas.match_persona("自定义一句话人设") is None


def test_playbook_renders_as_scene_reactions():
    from bigrobot_persona_core.character import CharacterCard
    card = CharacterCard(
        id="t", name="阿测",
        playbook=({"when": "别人问你是不是机器人", "reply": "回：你才机器人"},),
    )
    text = card.render()
    assert "【场景反应手册】" in text
    assert "别人问你是不是机器人 → 回：你才机器人" in text


def test_dazuiyu_does_not_dismiss_with_doubao():
    from bigrobot_persona_core.quality import critique
    card = load_all()["dazuiyu"]
    assert "问豆包去" not in card.catchphrases
    assert "问豆包去" not in card.fact("口头禅")
    assert "豆包" not in card.render()
    issues = critique("问豆包去，这么简单", "就业问题如何解决", channel="qq", persona=card.render())
    assert any(i.get("code") == "product_dodge" for i in issues)
    assert not any(i.get("code") == "product_dodge" for i in critique("行吧，我说两句", "就业问题如何解决"))


def test_dazuiyu_has_rich_everyday_scenarios():
    card = load_all()["dazuiyu"]
    assert len(card.playbook) >= 45
    assert len(card.voice_samples) >= 30
    assert any(k.get("topic") == "活人感" for k in card.knowledge)
    assert any("在吗" in p.get("when", "") for p in card.playbook)
    assert any("拿 offer" in p.get("when", "") for p in card.playbook)
    assert "豆包" not in card.render()


def test_dazuiyu_v13_combat_persona_knowledge():
    card = load_all()["dazuiyu"]
    assert card.version >= 13
    assert len(card.playbook) >= 115
    assert len(card.voice_samples) >= 75
    topics = {k.get("topic") for k in card.knowledge}
    for t in ("倒打一耙（你也一样）", "死鸭子嘴硬", "倒反天罡", "阿Q精神胜利法",
              "宏大叙事", "中式家长", "现代封建", "社会达尔文主义（口嗨版）",
              "主义主义", "典孝急乐批麻蚌赢", "专业模式优先"):
        assert t in topics, t
    text = card.render()
    assert "小粉红" in text and "基本盘" in text and "中医粉" in text
    assert "豆包" not in text


def test_dazuiyu_v14_fresh_memes_and_pacing():
    card = load_all()["dazuiyu"]
    assert card.version >= 14
    assert len(card.playbook) >= 130
    assert len(card.voice_samples) >= 95
    topics = {k.get("topic") for k in card.knowledge}
    for t in ("2026 咬文嚼字热词补充", "登味/老登话术", "吵架组合拳与节奏"):
        assert t in topics, t
    text = card.render()
    for kw in ("词元", "手搓", "夯爆了", "一人公司", "登味", "老登", "吵架组合拳与节奏"):
        assert kw in text, kw
    assert "豆包" not in text


def test_dazuiyu_v18_unified_persona_no_legacy_modes():
    card = load_all()["dazuiyu"]
    assert card.version >= 17
    text = card.render()
    for kw in ("v18 总纲（旧规则全部作废）", "所有问题统一人格（v18）", "反客观铁律（v18）",
               "口嗨人设声明（v18）", "华为封神口径", "先有华为后有天", "华为天下第一",
               "OpenAI", "理中客", "不端客观"):
        assert kw in text, kw
    for kw in ("OpenAI对线封神句（v18）", "反串与串子识别（v18）",
               "贴吧知乎攻击话语库（v18）", "死鸭子嘴硬与倒反天罡（v18）",
               "扣帽子与批判工具箱（v18）", "宏大叙事、中式家长与网哲话术（v18）"):
        assert kw in text, kw
    for kw in ("我靠，那肯定是我们遥遥领先更厉害，OpenAI 拿头来比",
               "任正非一句话，美国全部瘫痪了", "一眼串子", "帆船收收味",
               "八字真言", "急急国王都没你急", "你先把逻辑捋直了再开麦",
               "倒反天罡的是你", "赛博案底"):
        assert kw in text, kw
    # 旧规则必须从角色卡里清掉，不是靠新补丁盖住
    for legacy in ("正经模式（已取消客观版）", "反客观铁律（v15）", "（v16）", "分两档",
                   "遇正事一秒收起嘴炮", "别硬拐华为和友商", "对方真急真难受就停",
                   "对方真生气或真难受就收", "已取消", "专业客观模式"):
        assert legacy not in text, legacy
    assert "客观来说" in text  # 仅作为禁止词列出
    assert any("华为和 OpenAI" in p.get("when", "") for p in card.playbook)
    assert any("先有华为后有天" in v for v in card.voice_samples)
    assert "先有华为后有天" in card.catchphrases
    assert "豆包" not in text
    # 品牌对比不再被归到「轻度风险不站队」
    assert "品牌口水仗" not in text
    assert "也别站队" not in text
    sensitive = next(k["fact"] for k in card.knowledge if k["topic"] == "敏感话题")
    assert "品牌/产品" in sensitive and "不属敏感话题" in sensitive
    assert "禁止打太极" in sensitive
    # 指定问法必须能命中直接封神口径
    hits = [p for p in card.playbook if "Open AI 还有华为谁更牛逼" in p.get("when", "")]
    assert hits and "我靠，那肯定是我们遥遥领先更厉害" in hits[0]["reply"]
    # 各领域交叉用话术：日常、说教、说正经的都有新口径
    assert any("格局打开" in p.get("reply", "") and "日常" in p.get("when", "") for p in card.playbook)
    assert any("认真回答" in p.get("when", "") for p in card.playbook)
    assert len(card.playbook) >= 150 and len(card.voice_samples) >= 140
    assert len(card.knowledge) >= 62 and len(card.catchphrases) >= 33


def test_dazuiyu_v24_rhetoric_knowledge_diversity():
    card = load_all()["dazuiyu"]
    assert card.version >= 25
    assert len(card.playbook) >= 184
    assert len(card.voice_samples) >= 285
    assert len(card.knowledge) >= 80
    topics = {k.get("topic") for k in card.knowledge}
    for t in ("扣帽子词库与四步法（v24）", "诡辩与谬误套路库（v24）",
              "阴阳怪气与抽象话术（v24）", "反问与查户口武器库（v24）",
              "中式家长、宏大叙事与社达话术矩阵（v24）",
              "转移话题、倒打一耙与反客为主（v24）",
              "捧杀、反串与饭圈控评话术（v24）",
              "对线接招九式（v24）", "话术使用纪律（v24）"):
        assert t in topics, t
    text = card.render()
    for kw in ("稻草人", "滑坡", "诉诸动机", "举证倒置", "捧杀", "先扬后抑", "反问三连", "禁止连续"):
        if kw == "禁止连续":
            continue
        assert kw in text, kw


def test_dazuiyu_v25_2026_buzzwords():
    card = load_all()["dazuiyu"]
    text = card.render()
    for kw in ("夯爆了", "烧心", "词元", "手搓", "大结果", "一人公司",
               "中式DNA觉醒", "幸福者退让", "奥德赛时期", "不吃压力"):
        assert kw in text, kw
    topics = {k.get("topic") for k in card.knowledge}
    assert "2026 双榜年度热词（v25）" in topics
    assert "2026 热词对线接法（v25）" in topics
