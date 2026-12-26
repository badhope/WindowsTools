"""把模型回复文本翻成 LangBot 消息链：Plain / Face / Image 组件。

流程：strip_emoji + strip_markdown → [表情:名]/[名]/emoji → Face
      → [图片:URL] → Image(url) → [表情包:关键词] → EmoteLib 挑图 → Image(url / base64)
      → 可选拟人分段 → 每段一条 MessageChain。

绝不把 `[CQ:...]` 文本直接塞进 Plain：LangBot 的 aiocqhttp 适配器会把它转义成普通文字。
"""
from __future__ import annotations

import base64
import re

from langbot_plugin.api.entities.builtin.platform import message as platform_message

from .emote_lib import EMOTE_MARK_RE, EmoteLib
from .faces import FACE_ID_MAX, face_name_for_id, render
from .split import split_with_markers

_TOKEN_RE = re.compile(r"\[CQ:face,id=(\d+)\]|\[CQ:image,file=([^\]]+)\]")


def render_to_cq(text: str, lib: EmoteLib | None = None) -> str:
    """文本 → CQ 记号文本（中间产物，最终由 parse_cq_to_chain 变成组件）。"""
    out = render(text)
    if "[表情包" in out:
        out = lib.render(out) if lib is not None else EMOTE_MARK_RE.sub("", out)
    return out


def _is_http(value: str) -> bool:
    return value.lower().startswith(("http://", "https://"))


def _image_mime(raw: bytes) -> str:
    """Detect image MIME from magic bytes so Image(base64=...) is always a valid data URL."""
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if raw.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if raw.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return "image/webp"
    return "image/jpeg"


def _base64_data_url(b64: str) -> str:
    """Wrap raw base64 in data:<mime>;base64,... .

    LangBot 的 Image.get_bytes 和监控落库都要求 data URL；裸 base64（尤其 JPEG 常以 /9j/ 开头）
    会被当成路径或缺少 MIME，触发 Invalid inline image payload。
    """
    value = (b64 or "").strip()
    if value.startswith("data:"):
        return value
    if value.startswith("base64://"):
        value = value[len("base64://"):]
    try:
        raw = base64.b64decode(value, validate=True)
    except Exception:
        return f"data:image/jpeg;base64,{value}"
    return f"data:{_image_mime(raw)};base64,{value}"


def parse_cq_to_chain(cq_text: str):
    """CQ 记号文本 → MessageChain（只含 Plain / Face / Image）；没有有效内容返回 None。"""
    text = cq_text or ""
    components: list = []

    def add_plain(chunk: str) -> None:
        chunk = chunk.strip()
        if not chunk:
            return
        if components and isinstance(components[-1], platform_message.Plain):
            components[-1] = platform_message.Plain(text=components[-1].text + chunk)
        else:
            components.append(platform_message.Plain(text=chunk))

    pos = 0
    for m in _TOKEN_RE.finditer(text):
        if m.start() > pos:
            add_plain(text[pos:m.start()])
        pos = m.end()
        if m.group(1) is not None:
            fid = int(m.group(1))
            if 0 <= fid <= FACE_ID_MAX:
                components.append(platform_message.Face(
                    face_type="face", face_id=fid, face_name=face_name_for_id(fid),
                ))
        else:
            value = (m.group(2) or "").strip()
            if _is_http(value):
                components.append(platform_message.Image(url=value))
            elif value.startswith("base64://"):
                b64 = value[len("base64://"):].strip()
                if b64:
                    components.append(platform_message.Image(base64=_base64_data_url(b64)))
    if pos < len(text):
        add_plain(text[pos:])
    if not components:
        return None
    return platform_message.MessageChain(components)


def build_chains(
    text: str,
    lib: EmoteLib | None = None,
    *,
    split: bool = False,
    max_chunk: int = 90,
    max_parts: int = 3,
) -> list:
    """回复文本 → [MessageChain, ...]。空列表表示没有可发送内容。"""
    if not (text or "").strip():
        return []
    cq = render_to_cq(text, lib)
    if not cq.strip():
        return []
    if split and "```" not in (text or ""):
        parts = split_with_markers(cq, max_chunk=max_chunk, max_parts=max_parts)
    else:
        parts = [cq]
    chains = []
    for part in parts:
        chain = parse_cq_to_chain(part)
        if chain is not None and len(chain) > 0:
            chains.append(chain)
    return chains


def chain_text(chain) -> str:
    """MessageChain 里 Plain 文本拼接（测试/调试用）。"""
    return "".join(str(getattr(c, "text", "") or "") for c in (chain or [])
                   if isinstance(c, platform_message.Plain))


def chain_summary(chain) -> list[tuple]:
    """[(组件类型, 关键字段)]，便于测试断言。"""
    out = []
    for c in chain or []:
        if isinstance(c, platform_message.Plain):
            out.append(("Plain", c.text))
        elif isinstance(c, platform_message.Face):
            out.append(("Face", c.face_id, c.face_name))
        elif isinstance(c, platform_message.Image):
            out.append(("Image", c.url or "", (c.base64 or "")[:16]))
    return out