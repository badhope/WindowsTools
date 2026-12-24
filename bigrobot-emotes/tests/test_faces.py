"""QQ 表情表 / 别名 / emoji / markdown 净化 单测。"""
from __future__ import annotations

from bigrobot_emotes_core.faces import (
    ALIASES,
    EMOJI_FACE,
    FACES,
    FACE_ID_MAX,
    FACE_NAME_BY_ID,
    count_markers,
    face_name_for_id,
    render,
    render_faces,
    render_images,
    resolve_face,
    strip_emoji,
    strip_markdown,
)


def test_face_table_is_consistent():
    assert len(FACES) >= 70
    assert all(0 <= fid <= FACE_ID_MAX for fid in FACES.values())
    for name, fid in FACES.items():
        assert FACE_NAME_BY_ID[fid] == name
    for alias, target in ALIASES.items():
        assert target in FACES, alias
    for emo, face in EMOJI_FACE.items():
        assert face in FACES, (emo, face)


def test_resolve_face_names_and_aliases():
    assert resolve_face("得意") == (4, "得意")
    assert resolve_face(" 哈哈 ") == (13, "呲牙")
    assert resolve_face("ok") == (86, "OK")
    assert resolve_face("OK") == (86, "OK")
    assert resolve_face("no") == (85, "NO")
    assert resolve_face("开心") == (14, "微笑")
    assert resolve_face("不存在") is None
    assert resolve_face("") is None
    assert face_name_for_id(4) == "得意"
    assert face_name_for_id(333) == "face_333"


def test_render_named_numeric_and_bare_faces():
    assert render_faces("你好[表情:得意]") == "你好[CQ:face,id=4]"
    assert render_faces("(表情：哈哈)") == "[CQ:face,id=13]"
    assert render_faces("【表情: 微笑 】") == "[CQ:face,id=14]"
    assert render_faces("（表情:#192）") == "[CQ:face,id=192]"
    assert render_faces("[表情:#0]") == "[CQ:face,id=0]"
    assert render_faces("[表情:#999]") == ""
    assert render_faces("[表情:#339]") == ""
    assert render_faces("离谱[表情:根本不存在的名]了") == "离谱了"
    assert render_faces("[表情:ok] and [表情:NO]") == "[CQ:face,id=86] and [CQ:face,id=85]"


def test_bare_bracket_faces_whitelist_only():
    assert render_faces("好耶[得意]") == "好耶[CQ:face,id=4]"
    assert render_faces("[滑稽][吃瓜]") == "[CQ:face,id=178][CQ:face,id=146]"
    assert render_faces("[让我想想]") == "[CQ:face,id=171]"
    assert render_faces("[给我整笑了]") == "[CQ:face,id=200]"
    # 白名单外不动
    assert render_faces("[链接]") == "[链接]"
    assert render_faces("[1]") == "[1]"
    assert render_faces("[ok]") == "[ok]"
    # 换行/超长括号不动
    assert render_faces("[很长的不是表情的文字]") == "[很长的不是表情的文字]"


def test_render_images():
    assert render_images("看图[图片:https://example.com/a.png]") == "看图[CQ:image,file=https://example.com/a.png]"
    assert render_images("(图:http://x.test/y.jpg)") == "[CQ:image,file=http://x.test/y.jpg]"
    assert render_images("[图片:file:///etc/passwd]") == "[图片:file:///etc/passwd]"
    assert render_images("[图片]") == "[图片]"


def test_strip_emoji_converts_known_and_drops_rest():
    assert strip_emoji("哈哈😂👍") == "哈哈[表情:呲牙][表情:赞]"
    assert strip_emoji("✌️") == "[表情:胜利]"
    assert strip_emoji("❤️") == "[表情:爱你]"
    assert strip_emoji("🎉🎊") == ""
    assert strip_emoji("plain text 中文") == "plain text 中文"


def test_strip_markdown():
    assert strip_markdown("**加粗** 和 *斜体* 和 ~~删除~~") == "加粗 和 斜体 和 删除"
    assert strip_markdown("`code`") == "code"
    assert strip_markdown("# 标题\n\n> 引用\n- 项目1\n- 项目2") == "标题\n\n引用\n• 项目1\n• 项目2"
    assert strip_markdown("[文档](https://example.com/a)") == "文档 https://example.com/a"
    assert strip_markdown("a\n\n\n\nb") == "a\n\nb"


def test_render_full_pipeline():
    out = render("**好耶** [表情:得意]\n> 引用 `x`\n- 列表😂")
    assert "**" not in out and "`" not in out
    assert "[CQ:face,id=4]" in out
    assert "[CQ:face,id=13]" in out  # 😂 → 呲牙
    assert "标题" not in out and "引用 x" in out
    assert "• 列表" in out
    faces, images = count_markers(out)
    assert faces == 2 and images == 0
    assert count_markers("[CQ:image,file=http://a/b.png][CQ:face,id=4]") == (1, 1)

def test_strip_markdown_preserves_fenced_code_blocks():
    raw = "看代码：\n```python\n# 注释\nfor i in range(2):\n    print(f'{i}')\n```\n**完事**"
    out = strip_markdown(raw)
    assert "```python" in out
    assert "# 注释" in out
    assert "print(f'{i}')" in out
    assert "**" not in out
