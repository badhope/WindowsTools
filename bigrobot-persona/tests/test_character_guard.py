"""角色守卫测试：客服腔 / 身份漂移 / 禁忌词 / 口癖。"""
from __future__ import annotations

from bigrobot_persona_core.character import CharacterCard
from bigrobot_persona_core.character_guard import (
    check_generic_assistant,
    check_identity,
    check_reply,
    check_taboos,
    check_voice_signature,
)


def _card(**kw):
    base = dict(id="t", name="阿测", taboos=("不用「赋能」「闭环」这类黑话",),
                catchphrases=("先看日志",), voice_samples=("先看日志再说。",))
    base.update(kw)
    return CharacterCard(**base)


def test_generic_assistant_phrases():
    vs = check_generic_assistant("作为AI，很高兴为您服务。希望对你有帮助。")
    excerpts = {v.excerpt for v in vs}
    assert {"作为AI", "很高兴为您服务", "希望对你有帮助"} <= excerpts
    assert all(v.kind == "assistant_tone" for v in vs)


def test_identity_drift():
    vs = check_identity("我是AI，本助手来回答。", _card())
    assert {v.excerpt for v in vs} == {"我是AI", "本助手"}


def test_taboos_extract_quoted_words_only():
    vs = check_taboos("这个方案很赋能，我们要形成闭环。", _card())
    assert [v.excerpt for v in vs] == ["赋能", "闭环"]
    assert all(v.kind == "taboo" for v in vs)
    assert check_taboos("先看日志", _card()) == []


def test_taboo_name_never_flagged():
    card = _card(taboos=("不能叫「阿测」以外的名字",))
    assert check_taboos("我叫阿测", card) == []


def test_voice_signature_threshold_and_detection():
    card = _card()
    assert check_voice_signature("先看日志", card) == []  # 短回复不查
    long_lost = "这个问题我觉得应该先确认一下现象和影响范围然后再决定后续的处理方式。"
    vs = check_voice_signature(long_lost, card)
    assert len(vs) == 1 and vs[0].kind == "voice_lost"
    assert check_voice_signature("先看日志，" + long_lost, card) == []


def test_voice_signature_noop_without_catchphrases():
    card = _card(catchphrases=())
    assert check_voice_signature("这是一段很长很长的回复" * 5, card) == []


def test_check_reply_dedupes_and_feedback():
    r = check_reply("作为AI助手，本助手很高兴为您服务，不用赋能。", _card())
    assert not r.ok
    keys = [(v.kind, v.excerpt) for v in r.violations]
    assert len(keys) == len(set(keys))
    assert "assistant_tone" in r.kinds and "identity_drift" in r.kinds and "taboo" in r.kinds
    assert "重说一遍" in r.feedback()
    ok = check_reply("先看日志。", _card())
    assert ok.ok and ok.feedback() == ""
