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


def test_fifteen_builtin_cards_load():
    cards = load_all()
    assert len(cards) == 15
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
    assert len(personas.PRESETS) == 15
    assert personas.default().id == "zero"
    assert personas.get("tech").name == "椋"
    assert personas.get("nope") is None
    pub = personas.list_public(with_persona=False)
    assert pub["default_id"] == "zero"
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
