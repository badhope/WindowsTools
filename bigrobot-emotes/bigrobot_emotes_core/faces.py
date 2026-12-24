"""QQ 经典小黄脸、emoji→表情、markdown 净化（移植自 BigRobot `gateway/humanize.py`，MIT）。

与 BigRobot 的差异：这里输出的是中间记号 `[CQ:face,id=N]` / `[CQ:image,file=...]`，
由 `chain.py` 翻译成 LangBot 的 `platform_message.Face` / `Image` / `Plain` 组件——
绝不把 CQ 码当普通文本发给协议端。
"""
from __future__ import annotations

import re

# QQ 经典小黄脸（OneBot v11 face id）：只收高置信度、常用的表情
FACES: dict[str, int] = {
    "惊讶": 0, "撇嘴": 1, "发呆": 3, "得意": 4, "流泪": 5, "害羞": 6, "闭嘴": 7,
    "睡": 8, "大哭": 9, "尴尬": 10, "发怒": 11, "调皮": 12, "呲牙": 13, "微笑": 14,
    "难过": 15, "酷": 16, "偷笑": 20, "可爱": 21, "白眼": 22, "傲慢": 23, "困": 25,
    "惊恐": 26, "流汗": 27, "憨笑": 28, "悠闲": 29, "奋斗": 30, "咒骂": 31, "疑问": 32,
    "嘘": 33, "晕": 34, "折磨": 35, "衰": 36, "敲打": 38, "再见": 39, "擦汗": 40,
    "抠鼻": 41, "鼓掌": 42, "坏笑": 44, "鄙视": 46, "委屈": 47, "快哭了": 48,
    "阴险": 49, "亲亲": 50, "吓": 51, "可怜": 52, "赞": 76, "踩": 77, "握手": 78,
    "胜利": 79, "抱拳": 80, "勾引": 81, "拳头": 82, "差劲": 83, "爱你": 84,
    "NO": 85, "OK": 86, "吃瓜": 146, "问号": 148, "滑稽": 178,
    "抓狂": 19, "饥饿": 24, "骷髅": 37, "糗大了": 43, "示爱": 56, "抱抱": 57,
    "太阳": 74, "月亮": 75, "转圈": 88, "猪头": 89, "让我想想": 171,
    "冷漠": 192, "我酸了": 199, "给我整笑了": 200,
}
FACE_ID_MAX = 337
FACE_NAME_BY_ID: dict[int, str] = {v: k for k, v in FACES.items()}

ALIASES: dict[str, str] = {
    "哈哈": "呲牙", "笑": "呲牙", "高兴": "呲牙", "笑哭": "憨笑", "捂脸": "憨笑",
    "生气": "发怒", "愤怒": "发怒", "疑惑": "疑问", "问": "疑问", "什么": "问号",
    "吃鲸": "惊讶", "震惊": "惊讶", "冷汗": "流汗", "汗": "流汗", "阴笑": "阴险",
    "点赞": "赞", "牛": "赞", "6": "赞", "六": "赞", "ok": "OK", "yes": "OK",
    "no": "NO", "不行": "NO", "斜眼": "滑稽", "哭": "大哭", "泪": "流泪",
    "困了": "困", "睡觉": "睡", "晚安": "睡",
    "开心": "微笑", "笑死": "呲牙", "无语": "流汗", "流汗了": "流汗", "生气气": "发怒",
}

_FACE_RE = re.compile(r"[\[（(【]\s*表情\s*[:：]\s*([^\]）)】]{1,12}?)\s*[\]）)】]")
_FACE_NUM_RE = re.compile(r"[\[（(【]\s*表情\s*[:：]\s*#\s*(\d{1,3})\s*[\]）)】]")
_IMG_RE = re.compile(r"[\[（(【]\s*(?:图片|图)\s*[:：]\s*(https?://[^\]）)】\s]{4,})\s*[\]）)】]")
# 裸格式：LLM 天然爱写 [得意] [滑稽]——只认 FACES 里的精确名字，白名单外一律不动
_BARE_FACE_RE = re.compile(r"\[([^\[\]:：]{1,6})\]")

_MD_PATTERNS: list[tuple[re.Pattern, str]] = [
    (re.compile(r"\*\*\*(.+?)\*\*\*"), r"\1"),
    (re.compile(r"\*\*(.+?)\*\*"), r"\1"),
    (re.compile(r"__(.+?)__"), r"\1"),
    (re.compile(r"~~(.+?)~~"), r"\1"),
    (re.compile(r"(?<!\w)\*(?!\s)([^*\n]+?)\*(?!\w)"), r"\1"),
    (re.compile(r"`([^`\n]+?)`"), r"\1"),
    (re.compile(r"^[ \t]{0,3}#{1,6}[ \t]+", re.M), ""),
    (re.compile(r"^[ \t]{0,3}>[ \t]?", re.M), ""),
    (re.compile(r"\[([^\]\[]{1,40})\]\((https?://[^)\s]{4,})\)"), r"\1 \2"),
    (re.compile(r"^\s*[-*]\s+", re.M), "• "),
    (re.compile(r"\n{3,}"), "\n\n"),
]


_FENCE_RE = re.compile(r"```.*?```", re.S)


def strip_markdown(text: str) -> str:
    """剥掉 markdown 格式符号（QQ 纯文本环境），代码块原样保留（别把代码洗坏）。"""
    out = text or ""
    blocks: list[str] = []

    def _stash(m: re.Match) -> str:
        blocks.append(m.group(0))
        return f"\ue010{len(blocks) - 1}\ue011"

    out = _FENCE_RE.sub(_stash, out)
    for pat, rep in _MD_PATTERNS:
        out = pat.sub(rep, out)
    for i, block in enumerate(blocks):
        out = out.replace(f"\ue010{i}\ue011", block)
    return out


def resolve_face(name: str) -> tuple[int, str] | None:
    """名字 / 别名 → (face_id, 规范名)；不认识返回 None。"""
    raw = (name or "").strip()
    if not raw:
        return None
    if raw in FACES:
        key = raw
    else:
        key = ALIASES.get(raw) or ALIASES.get(raw.lower())
    if not key:
        return None
    fid = FACES.get(key)
    if fid is None or fid > FACE_ID_MAX:
        return None
    return fid, key


def face_name_for_id(fid: int) -> str:
    return FACE_NAME_BY_ID.get(fid, f"face_{fid}")


def render_faces(text: str) -> str:
    """[表情:名] / (表情:名) / [表情:#N] / [名] → [CQ:face,id=N]；未知名字整个删除。"""
    def sub(m: re.Match) -> str:
        hit = resolve_face(m.group(1))
        return f"[CQ:face,id={hit[0]}]" if hit else ""

    def sub_bare(m: re.Match) -> str:
        name = m.group(1).strip()
        if name in FACES and FACES[name] <= FACE_ID_MAX:
            return f"[CQ:face,id={FACES[name]}]"
        return m.group(0)

    def sub_num(m: re.Match) -> str:
        fid = int(m.group(1))
        return f"[CQ:face,id={fid}]" if 0 <= fid <= FACE_ID_MAX else ""

    out = text or ""
    out = _FACE_NUM_RE.sub(sub_num, out)
    out = _FACE_RE.sub(sub, out)
    return _BARE_FACE_RE.sub(sub_bare, out)


def render_images(text: str) -> str:
    """[图片:https://...] → [CQ:image,file=https://...]。"""
    return _IMG_RE.sub(lambda m: f"[CQ:image,file={m.group(1)}]", text or "")


# 表情符号清洗：QQ 纯文本里 emoji 会显示成方框，而且模型用了 emoji 就等于绕过了拟人体系
_EMOJI_RE = re.compile(
    "[" "\U0001F300-\U0001FAFF" "\U00002600-\U000027BF" "\U0001F1E6-\U0001F1FF"
    "\U00002B00-\U00002BFF" "\U0000FE0F" "\U0000200D" "]+")

# 常见 emoji → QQ 内置表情名（名字必须在 FACES 里）
EMOJI_FACE: dict[str, str] = {
    "😂": "呲牙", "🤣": "憨笑", "😊": "微笑", "😄": "呲牙", "😁": "呲牙",
    "😆": "呲牙", "😉": "调皮", "😍": "爱你", "🥰": "爱你", "😘": "亲亲",
    "😏": "坏笑", "😎": "酷", "🤔": "让我想想", "🙄": "白眼", "😳": "害羞",
    "😱": "惊恐", "😨": "惊恐", "😰": "擦汗", "😅": "擦汗", "😓": "擦汗",
    "😭": "大哭", "😢": "流泪", "😡": "发怒", "😠": "发怒", "😤": "傲慢",
    "😴": "睡", "🥱": "困", "🤯": "抓狂", "😵": "晕", "😬": "尴尬",
    "🙃": "撇嘴", "😐": "冷漠", "😒": "鄙视", "😖": "折磨", "😞": "难过",
    "👍": "赞", "👎": "踩", "👏": "鼓掌", "🙏": "抱拳", "🤝": "握手",
    "✌️": "胜利", "✌": "胜利", "💪": "奋斗", "👊": "拳头", "❤️": "爱你",
    "❤": "爱你", "💔": "快哭了", "🤡": "滑稽", "💩": "猪头", "🌙": "月亮",
    "☀️": "太阳", "☀": "太阳", "❓": "问号", "❔": "问号", "😀": "微笑",
    "🙂": "微笑", "😮": "惊讶", "😲": "惊讶",
}


def strip_emoji(text: str) -> str:
    """已知 emoji → [表情:名]（给 render_faces 统一出口），其余 emoji 字符直接删除。"""
    out = text or ""
    for emo, face in EMOJI_FACE.items():
        if emo in out:
            out = out.replace(emo, f"[表情:{face}]")
    return _EMOJI_RE.sub("", out)


def render(text: str) -> str:
    """统一出文本口：剥 emoji + markdown → 表情/图片翻成 CQ 记号（[表情包:..] 留给 EmoteLib）。"""
    return render_images(render_faces(strip_markdown(strip_emoji(text))))


def count_markers(cq_text: str) -> tuple[int, int]:
    """统计 CQ 文本里表情与图片的个数。"""
    return len(re.findall(r"\[CQ:face,id=\d+\]", cq_text or "")), len(re.findall(r"\[CQ:image,file=", cq_text or ""))