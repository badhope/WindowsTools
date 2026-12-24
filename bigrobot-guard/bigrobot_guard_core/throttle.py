"""拟人化发送节流：别秒回、别刷屏、别把群搞疯。

移植自 BigRobot `gateway/humanize.py`（MIT）的 `send_delay` 与 `GroupThrottle`：
- send_delay：发送前拟人延迟 = 打字时间（按字数 / 语速）+ 抖动（群聊再多一层「犹豫」）。
  真人不可能 0.2 秒回一大段话；自动化检测最敏感的就是规律性秒回。
- GroupThrottle：群聊频控 = 随机化最小间隔（±20%，固定间隔本身就是可检测的节律）
  + 每群每小时上限。超过上限的回复**静默丢弃**——宁可少说一句，也不能被检测成自动化。
"""
from __future__ import annotations

import random
import time

DEFAULT_TYPING_CPS = 14.0   # 拟打字速度：每秒约 14 字
DEFAULT_DELAY_CAP = 22.0    # 单条延迟上限（秒）
DEFAULT_GROUP_MIN_GAP = 10.0
DEFAULT_GROUP_HOURLY_CAP = 18


def send_delay(
    text_len: int,
    is_group: bool,
    rng=random.random,
    *,
    typing_cps: float = DEFAULT_TYPING_CPS,
    delay_cap: float = DEFAULT_DELAY_CAP,
) -> float:
    """发送前拟人延迟 = 打字时间 + 抖动（群聊再多一层"犹豫"）。"""
    base = 0.8 + max(0, int(text_len)) / max(float(typing_cps), 1.0)
    jitter = rng() * 1.6
    if is_group:
        base += rng() * 3.0
    return round(min(float(delay_cap), base + jitter), 2)


class GroupThrottle:
    """群聊频控：随机化最小间隔 + 每小时上限。超过上限时调用方应静默放弃。"""

    def __init__(
        self,
        min_gap: float = DEFAULT_GROUP_MIN_GAP,
        hourly_cap: int = DEFAULT_GROUP_HOURLY_CAP,
        now=time.monotonic,
        rng=random.random,
    ):
        self.min_gap = max(0.0, float(min_gap))
        self.cap = max(0, int(hourly_cap))
        self._sent: dict[str, list[float]] = {}
        self._now = now
        self._rng = rng

    def wait_seconds(self, chat_id: str) -> float:
        """距上次发送还需等多久（秒）；-1 表示本小时已达上限，应静默放弃。"""
        now = self._now()
        stamps = [t for t in self._sent.get(chat_id, []) if now - t < 3600]
        self._sent[chat_id] = stamps
        if self.cap and len(stamps) >= self.cap:
            return -1.0
        if not stamps:
            return 0.0
        elapsed = now - max(stamps)
        # 间隔本身带 ±20% 随机化：固定间隔同样是可以被检测的节律
        need = self.min_gap * (0.8 + self._rng() * 0.4)
        return max(0.0, need - elapsed)

    def record(self, chat_id: str) -> None:
        self._sent.setdefault(chat_id, []).append(self._now())

    def sent_last_hour(self, chat_id: str) -> int:
        """调试/状态命令用：最近一小时已发条数。"""
        now = self._now()
        return sum(1 for t in self._sent.get(chat_id, []) if now - t < 3600)

    def reset(self) -> None:
        self._sent.clear()