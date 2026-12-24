"""拟人分段：把长回复拆成几条连发（移植自 BigRobot `gateway/humanize.py::split_reply`，MIT）。"""
from __future__ import annotations

import re


def split_reply(text: str, max_chunk: int = 90, max_parts: int = 3) -> list[str]:
    """按句子拆分长回复，模拟真人连发几条短消息。

    - 短回复（<= max_chunk）原样返回单条；
    - 按句末标点切句后贪婪合并到 max_chunk；
    - 超过 max_parts 时剩余全部并入最后一条，绝不丢内容；
    - 含 [CQ: 的文本不拆（CQ 码是原子的，从中间切开会变成半截乱码）。
    """
    text = (text or "").strip()
    if not text:
        return []
    max_chunk = max(2, int(max_chunk))
    max_parts = max(1, int(max_parts))
    if "[CQ:" in text:
        return [text]
    if len(text) <= max_chunk or max_parts == 1:
        return [text]
    sentences = [s.strip() for s in re.split(r"(?<=[。！？!?…])\s*", text) if s.strip()]
    if len(sentences) <= 1:
        head = [text[i:i + max_chunk] for i in range(0, len(text), max_chunk)]
        if len(head) <= max_parts:
            return head
        fixed = head[:max_parts - 1]
        fixed.append(text[(max_parts - 1) * max_chunk:])
        return fixed
    chunks: list[str] = []
    buf = ""
    consumed = 0
    for idx, s in enumerate(sentences):
        if buf and len(buf) + len(s) + 1 > max_chunk:
            chunks.append(buf)
            buf = s
            consumed = idx + 1
            if len(chunks) >= max_parts - 1:
                break
        else:
            buf = f"{buf} {s}" if buf else s
            consumed = idx + 1
    if len(chunks) >= max_parts - 1:
        rest = " ".join(sentences[consumed:]).strip()
        tail = f"{buf} {rest}".strip() if buf and rest else (buf or rest)
        if tail:
            chunks.append(tail)
        return chunks[:max_parts]
    if buf:
        chunks.append(buf)
    return chunks or [text]


# ---------------------------------------------------------------------------
# 拆分前保护记号：[CQ:face,id=4] / [CQ:image,file=...] / [表情包:猫]
# 用私有区单字符 \ue000N\ue001 占位，让 split_reply 的「含 CQ 不拆」规则不生效，
# 这样带表情的长回复也能分段；拆完再按编号还原，CQ 码不会被拦腰截断。
# ---------------------------------------------------------------------------
_MARKER_RE = re.compile(r"\[CQ:[^\]]+\]|\[(?:表情包)\s*[:：][^\]]{1,16}?\]")
_PH_RE = re.compile(r"\ue000(\d+)\ue001")


def protect_markers(text: str) -> tuple[str, list[str]]:
    markers: list[str] = []

    def sub(m: re.Match) -> str:
        markers.append(m.group(0))
        return f"\ue000{len(markers) - 1}\ue001"

    return _MARKER_RE.sub(sub, text or ""), markers


def restore_markers(text: str, markers: list[str]) -> str:
    def sub(m: re.Match) -> str:
        i = int(m.group(1))
        return markers[i] if 0 <= i < len(markers) else ""

    return _PH_RE.sub(sub, text or "")


def split_with_markers(text: str, max_chunk: int = 90, max_parts: int = 3) -> list[str]:
    """带记号保护的 split_reply：每个返回片段里的 CQ/表情包记号都是完整的。"""
    masked, markers = protect_markers(text)
    parts = split_reply(masked, max_chunk=max_chunk, max_parts=max_parts)
    out = []
    for p in parts:
        restored = restore_markers(p, markers).strip()
        if restored:
            out.append(restored)
    return out or ([text.strip()] if (text or "").strip() else [])