"""build_chains / parse_cq_to_chain 单测：文本 → LangBot 的 Plain/Face/Image 组件。"""
from __future__ import annotations

import base64

from langbot_plugin.api.entities.builtin.platform import message as platform_message

from bigrobot_emotes_core.chain import build_chains, chain_summary, chain_text, parse_cq_to_chain, render_to_cq
from bigrobot_emotes_core.emote_lib import EmoteLib


def _one(text, **kw):
    chains = build_chains(text, **kw)
    assert len(chains) == 1
    return chain_summary(chains[0])


def test_plain_text():
    assert _one("  你好呀  ") == [("Plain", "你好呀")]
    assert build_chains("") == [] and build_chains("   ") == []


def test_faces_and_plain_merged():
    assert _one("好耶[表情:得意]") == [("Plain", "好耶"), ("Face", 4, "得意")]
    assert _one("[得意]太棒了[吃瓜]") == [("Face", 4, "得意"), ("Plain", "太棒了"), ("Face", 146, "吃瓜")]
    # 未知表情被删掉，两侧文字合并成一段 Plain
    assert _one("你好[表情:根本不存在的名]呀") == [("Plain", "你好呀")]
    # emoji 转成原生表情
    assert _one("笑死😂") == [("Plain", "笑死"), ("Face", 13, "呲牙")]
    # 数字形式
    assert _one("[表情:#192]") == [("Face", 192, "冷漠")]


def test_markdown_is_stripped_but_text_kept():
    assert _one("**重点** 和 `x`") == [("Plain", "重点 和 x")]
    assert _one("# 标题\n- 第一项\n- 第二项") == [("Plain", "标题\n• 第一项\n• 第二项")]


def test_image_marker_becomes_image_component():
    out = _one("看图[图片:https://example.com/a.png]")
    assert out[0] == ("Plain", "看图")
    assert out[1][0] == "Image" and out[1][1] == "https://example.com/a.png"


def test_emote_lib_http_and_local_file(tmp_path):
    p = tmp_path / "dog.png"
    p.write_bytes(b"DOGBYTES")
    lib = EmoteLib(
        [
            {"kind": "image", "summary": "猫", "data": "https://cdn.test/cat.gif"},
            {"kind": "image", "summary": "狗", "data": str(p)},
            {"kind": "mface", "summary": "商城猫", "data": "[CQ:mface,emoji_id=3]"},
        ],
        base_dir=str(tmp_path),
    )
    out = _one("来[表情包:猫]", lib=lib)
    assert out == [("Plain", "来"), ("Image", "https://cdn.test/cat.gif", "")]

    out2 = _one("看狗[表情包:狗]", lib=lib)
    assert out2[0] == ("Plain", "看狗")
    assert out2[1][0] == "Image" and out2[1][2]  # base64 以 b64 形式写入组件
    chains = build_chains("看狗[表情包:狗]", lib=lib)
    img = [c for c in chains[0] if isinstance(c, platform_message.Image)][0]
    assert img.base64.startswith("data:image/jpeg;base64,")
    assert base64.b64decode(img.base64.split(";base64,", 1)[1]) == b"DOGBYTES"

    # JPEG 裸 base64 常以 /9j/ 开头：必须包成 data URL，否则 LangBot 监控/媒体缓存会报 Invalid inline image payload
    jpg = tmp_path / "laugh.jpg"
    jpg.write_bytes(b"\xff\xd8\xff\xe0JPEGDATA")
    lib2 = EmoteLib([{"kind": "image", "summary": "捧腹大笑", "data": str(jpg)}], base_dir=str(tmp_path))
    chain2 = build_chains("笑死[表情包:捧腹大笑]", lib=lib2)[0]
    img2 = [c for c in chain2 if isinstance(c, platform_message.Image)][0]
    assert img2.base64.startswith("data:image/jpeg;base64,")
    assert img2.base64.split(";base64,", 1)[1].startswith("/9j/")

    # 没有命中：标记被删，不发随机图
    assert _one("无语[表情包:机甲]", lib=lib) == [("Plain", "无语")]
    # 只有 mface 能匹配时也不发（LangBot 不能回放 mface）
    assert build_chains("[表情包:商城猫]", lib=lib) == []
    # 没传库时标记同样被删掉，绝不把原文发给用户
    assert _one("你好[表情包:猫]") == [("Plain", "你好")]


def test_marker_only_reply_yields_no_chains():
    assert build_chains("[表情包:猫]") == []
    assert build_chains("[表情:不存在的表情]") == []


def test_split_long_reply_into_multiple_chains():
    text = (
        "第一句话讲的是今天天气真的非常不错，适合出去走走。"
        "第二句话说的是楼下新开了一家面馆，味道据说相当可以。"
        "第三句话提醒你记得带伞，傍晚可能会有一场小雨。"
        "第四句话是结尾，祝你今天过得开心。"
    )
    chains = build_chains(text, split=True, max_chunk=30, max_parts=3)
    assert 2 <= len(chains) <= 3
    joined = "".join(chain_text(c) for c in chains).replace(" ", "")
    for phrase in ("第一句话", "第二句话", "第三句话", "第四句话"):
        assert phrase in joined
    # 不拆则只有一条
    assert len(build_chains(text, split=False)) == 1
    assert len(build_chains(text, split=True, max_parts=1)) == 1


def test_split_keeps_face_markers_whole_across_parts():
    text = (
        "第一句比较长一些带个表情[表情:得意]继续写点内容让它超过一段。"
        "第二句也比较长一些带上图片[图片:https://example.com/x.png]又写一些字。"
        "第三句同样很长要继续拆开看看效果到底如何。第四句收尾。"
    )
    chains = build_chains(text, split=True, max_chunk=30, max_parts=3)
    assert len(chains) >= 2
    faces = sum(1 for c in chains for comp in c if isinstance(comp, platform_message.Face))
    images = sum(1 for c in chains for comp in c if isinstance(comp, platform_message.Image))
    assert faces == 1 and images == 1
    for c in chains:
        for comp in c:
            if isinstance(comp, platform_message.Plain):
                assert "[CQ:" not in comp.text and "\ue000" not in comp.text


def test_parse_cq_handles_empty_and_invalid():
    assert parse_cq_to_chain("") is None
    assert parse_cq_to_chain("[CQ:face,id=9999]") is None
    assert parse_cq_to_chain("[CQ:image,file=file:///etc/passwd]") is None
    chain = parse_cq_to_chain("[CQ:image,file=base64://QUJD]")
    summary = chain_summary(chain)
    assert summary[0][0] == "Image" and summary[0][2] == "data:image/jpeg;"


def test_render_to_cq_orders_emoji_before_faces():
    cq = render_to_cq("😎 酷[表情:酷]")
    assert cq.count("[CQ:face,id=16]") == 2

def test_code_fence_is_preserved_and_not_split():
    raw = "看这个：\n```python\nfor i in range(3):\n    print(i)\n```"
    chains = build_chains(raw, split=True, max_chunk=20, max_parts=3)
    assert len(chains) == 1
    text = chain_text(chains[0])
    assert "```python" in text
    assert "for i in range(3):" in text
    assert "print(i)" in text
