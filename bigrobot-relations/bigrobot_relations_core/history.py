"""On-demand OneBot group history formatting for the fetch_group_history tool.

Pure Python helpers so tests don't need NapCat; the plugin itself does the HTTP
request to NapCat's local OneBot HTTP server.
"""
from __future__ import annotations

import time

from .store import clean_text, is_blocked_text, is_bot_name

HISTORY_LIMIT_MAX = 100
HISTORY_ITEM_MAX_CHARS = 180
HISTORY_TOTAL_MAX_CHARS = 9000

_KIND_PLACEHOLDERS = {
    "image": "[图片]",
    "face": "[表情]",
    "record": "[语音]",
    "video": "[视频]",
    "file": "[文件]",
    "forward": "[合并转发]",
    "json": "[卡片]",
    "card": "[卡片]",
    "markdown": "[卡片]",
    "music": "[音乐]",
    "share": "[链接]",
}


def _sender_name(message: dict) -> str:
    sender = message.get("sender") or {}
    card = str(sender.get("card") or "").strip()
    nick = str(sender.get("nickname") or "").strip()
    return card or nick or f"群友{str(message.get('user_id') or '')[-4:]}"


def _message_text(message: dict) -> str:
    segments = message.get("message")
    parts: list[str] = []
    if isinstance(segments, list):
        for seg in segments:
            if not isinstance(seg, dict):
                continue
            kind = str(seg.get("type") or "").lower()
            data = seg.get("data") or {}
            if kind == "text":
                parts.append(str(data.get("text") or ""))
            elif kind == "at":
                # @ names are noisy for background reading; keep raw only if needed.
                continue
            elif kind == "reply":
                continue
            elif kind in _KIND_PLACEHOLDERS:
                parts.append(_KIND_PLACEHOLDERS[kind])
            elif kind in ("poke", "shake", "dice", "rps"):
                continue
            else:
                parts.append("[消息]")
    elif isinstance(segments, str):
        parts.append(segments)
    if not parts:
        raw = str(message.get("raw_message") or "").strip()
        if raw:
            parts.append(raw)
    text = " ".join(p.strip() for p in parts if p and p.strip())
    return clean_text(text, HISTORY_ITEM_MAX_CHARS)


def format_history_messages(
    messages: list[dict],
    bot_ids: set[str],
    *,
    limit: int = HISTORY_LIMIT_MAX,
    max_total_chars: int = HISTORY_TOTAL_MAX_CHARS,
) -> list[str]:
    """Convert OneBot get_group_msg_history messages to compact newest-kept lines.

    Filters bot accounts, empty/media-only failures, credentials and prompt
    injection; keeps at most ``limit`` and drops oldest when over total chars.
    """
    limit = max(1, min(int(limit or HISTORY_LIMIT_MAX), HISTORY_LIMIT_MAX))
    bots = {str(x) for x in (bot_ids or set())}
    lines: list[str] = []
    for msg in list(messages or [])[-limit:]:
        if not isinstance(msg, dict):
            continue
        uid = str(msg.get("user_id") or (msg.get("sender") or {}).get("user_id") or "")
        if uid in bots:
            continue
        text = _message_text(msg)
        if not text or is_blocked_text(text):
            continue
        name = clean_text(_sender_name(msg), 24)
        if is_bot_name(name):
            continue
        ts = int(msg.get("time") or 0)
        stamp = time.strftime("%H:%M", time.localtime(ts)) if ts > 0 else ""
        lines.append(f"{stamp} {name}：{text}".strip())

    capped: list[str] = []
    used = 0
    for line in reversed(lines):
        cost = len(line) + 1
        if capped and used + cost > max_total_chars:
            break
        capped.append(line)
        used += cost
    capped.reverse()
    return capped