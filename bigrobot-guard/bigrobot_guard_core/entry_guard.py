"""入口防刷闸门：限制同一群在短时间内的 @/回复触发次数，避免多人连 @ 把 LLM 管线打满。"""
from __future__ import annotations

import time
from collections import deque


class EntryGuard:
    """按群维护触发时间戳的滑动窗口；超过限制直接丢弃，不进入 LLM。"""

    def __init__(self, window_s: float = 10.0, max_triggers: int = 3, now=time.time):
        self.window_s = max(1.0, float(window_s))
        self.max_triggers = max(1, int(max_triggers))
        self._now = now
        self._hits: dict[str, deque[float]] = {}
        self._max_chats = 500

    def allow_trigger(self, chat_id: str, now: float | None = None) -> bool:
        t = self._now() if now is None else now
        key = str(chat_id or "")
        if not key:
            return True
        q = self._hits.get(key)
        if q is None:
            q = self._hits[key] = deque()
            if len(self._hits) > self._max_chats:
                self._hits.pop(next(iter(self._hits)))
        while q and t - q[0] > self.window_s:
            q.popleft()
        if len(q) >= self.max_triggers:
            return False
        q.append(t)
        return True

    def reset(self) -> None:
        self._hits.clear()