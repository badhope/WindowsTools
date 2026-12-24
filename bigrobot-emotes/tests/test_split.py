"""拟人分段 split_reply / 记号保护 单测。"""
from __future__ import annotations

from bigrobot_emotes_core.split import protect_markers, restore_markers, split_reply, split_with_markers


def test_short_and_empty():
    assert split_reply("") == []
    assert split_reply("   ") == []
    assert split_reply("短句") == ["短句"]
    assert split_reply("啊" * 90) == ["啊" * 90]


def test_sentences_greedy_merge_and_never_lose_content():
    s1 = "第一句话大概有二十个字左右用来测试分段功能。"
    s2 = "第二句话也有二十来个字，继续测试贪心合并。"
    s3 = "第三句话稍微短一点点。"
    s4 = "第四句话是最后一句，不能被弄丢。"
    text = s1 + s2 + s3 + s4
    parts = split_reply(text, max_chunk=40, max_parts=3)
    assert 2 <= len(parts) <= 3
    joined = "".join(parts).replace(" ", "")
    for s in (s1, s2, s3, s4):
        assert s in joined
    assert all(len(p) <= 40 for p in parts[:-1])  # 除最后一条（合并剩余）外不超长


def test_max_parts_merges_rest_into_last():
    text = "第一句。第二句。第三句。第四句。第五句。"
    parts = split_reply(text, max_chunk=8, max_parts=2)
    assert len(parts) == 2
    assert parts[0] == "第一句。"
    assert "第二句。" in parts[1] and "第五句。" in parts[1]
    assert split_reply(text, max_chunk=8, max_parts=1) == [text]


def test_no_punctuation_hard_split():
    text = "字" * 25
    parts = split_reply(text, max_chunk=10, max_parts=2)
    assert len(parts) == 2
    assert parts[0] == "字" * 10
    assert parts[1] == "字" * 15  # 剩余全部塞进最后一条

    parts3 = split_reply(text, max_chunk=10, max_parts=5)
    assert [len(p) for p in parts3] == [10, 10, 5]


def test_cq_text_is_never_split():
    text = "这是一段很长的文字。" * 5 + "[CQ:image,file=base64://AAAA]"
    assert split_reply(text, max_chunk=20, max_parts=3) == [text]


def test_protect_and_restore_roundtrip():
    text = "前[CQ:face,id=4]中[表情包:猫]后"
    masked, markers = protect_markers(text)
    assert "[CQ:" not in masked and "表情包" not in masked
    assert markers == ["[CQ:face,id=4]", "[表情包:猫]"]
    assert restore_markers(masked, markers) == text


def test_split_with_markers_keeps_tokens_atomic():
    cq = "[CQ:face,id=4]"
    text = f"第一句比较长需要拆开看看{cq}。第二句也比较长需要拆开看看。第三句同样很长需要拆开。第四句结束。"
    parts = split_with_markers(text, max_chunk=28, max_parts=3)
    assert len(parts) >= 2
    assert sum(p.count(cq) for p in parts) == 1  # CQ 码只出现一次且完整
    for p in parts:
        assert "\ue000" not in p and "\ue001" not in p
        assert ("[CQ:" not in p) or (cq in p)  # 只可能整块出现，绝不会是半截 CQ 码
    joined = "".join(parts).replace(" ", "")
    for phrase in ("第一句", "第二句", "第三句", "第四句结束"):
        assert phrase in joined


def test_split_with_markers_without_markers_equals_split_reply():
    text = "短。"
    assert split_with_markers(text, 90, 3) == ["短。"]
    assert split_with_markers("", 90, 3) == []