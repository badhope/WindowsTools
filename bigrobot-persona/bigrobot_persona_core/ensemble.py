"""多模型并行择优（移植自 BigRobot core/ensemble.py）。

评分只看「人设硬伤 / 客服腔 / 长度 / 信息量」四类，用确定性规则而不是再叫裁判模型：
省一次调用，结果可复现、可单测。
"""
from __future__ import annotations

import re

from . import quality

_IDEAL_MIN, _IDEAL_MAX = 8, 160


def score_answer(text: str, query: str = "", channel: str = "") -> float:
    """给一版答案打分；分越高越好。"""
    t = (text or "").strip()
    if not t:
        return -100.0
    s = 0.0
    for issue in quality.critique(t, query, channel=channel):
        sev = str(issue.get("severity") or "")
        s -= {"high": 25.0, "mid": 4.0, "low": 1.0}.get(sev, 1.0)
    n = len(t)
    if n < _IDEAL_MIN:
        s -= 2.0
    elif _IDEAL_MIN <= n <= _IDEAL_MAX:
        s += 3.0
    elif n > 240:
        s -= 3.0
    if re.search(r"\d", t):
        s += 1.0
    if re.search(r"(我这就|稍等|正在为你|马上为你)", t):
        s -= 6.0
    return round(s, 3)


def choose(candidates: list[dict], query: str = "", channel: str = "",
           persona: str = "") -> tuple[int, list[float]]:
    """从多版答案里挑一版，返回 (下标, 各版分数)。全空时返回 (-1, [])。"""
    if not candidates:
        return -1, []
    scores = [score_answer_with_persona(str(c.get("answer") or ""), query, channel, persona)
              for c in candidates]
    best = max(range(len(scores)), key=lambda i: scores[i])
    if scores[best] <= -100:
        return -1, scores
    return best, scores


def score_answer_with_persona(text: str, query: str = "", channel: str = "", persona: str = "") -> float:
    """同 score_answer，但把角色人设传给 identity_missing 检查（多角色场景用）。"""
    t = (text or "").strip()
    if not t:
        return -100.0
    s = 0.0
    for issue in quality.critique(t, query, channel=channel, persona=persona):
        sev = str(issue.get("severity") or "")
        s -= {"high": 25.0, "mid": 4.0, "low": 1.0}.get(sev, 1.0)
    n = len(t)
    if n < _IDEAL_MIN:
        s -= 2.0
    elif _IDEAL_MIN <= n <= _IDEAL_MAX:
        s += 3.0
    elif n > 240:
        s -= 3.0
    if re.search(r"\d", t):
        s += 1.0
    if re.search(r"(我这就|稍等|正在为你|马上为你)", t):
        s -= 6.0
    return round(s, 3)
