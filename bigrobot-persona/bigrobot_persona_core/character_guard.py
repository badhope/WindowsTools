"""角色设定一致性校验：防止角色「说着说着就不是他了」（移植自 BigRobot core/character_guard.py）。

判据来自角色卡自己声明：taboos 引号里的词命中即违规；catchphrases 用于口癖检查；
所有角色都不该出现的通用助手腔 / 身份漂移词写死在常量里。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .character import CharacterCard

GENERIC_ASSISTANT_PHRASES = (
    "作为AI", "作为 AI", "作为一个AI", "作为人工智能",
    "希望这能帮到你", "希望对你有帮助", "希望以上",
    "有什么可以帮您的", "很高兴为您服务", "请问还有什么",
    "总的来说", "综上所述", "值得注意的是",
)

IDENTITY_DRIFT_PHRASES = (
    "本助手", "我是AI", "我是 AI", "我是一个AI", "我是语言模型",
    "我只是个程序", "我作为助手", "我的算法",
)


@dataclass
class Violation:
    """一条违规。kind 用于统计，detail 用于给模型的原话反馈。"""

    kind: str
    detail: str
    excerpt: str = ""


@dataclass
class CheckResult:
    ok: bool
    violations: list[Violation] = field(default_factory=list)

    @property
    def kinds(self) -> set[str]:
        return {v.kind for v in self.violations}

    def feedback(self) -> str:
        """生成给模型看的一句话修正要求（用于重写）。"""
        if self.ok:
            return ""
        parts = [f"- {v.detail}" for v in self.violations]
        return ("上面这段回答不像这个角色会说的话，问题在这儿：\n"
                + "\n".join(parts)
                + "\n请用这个角色的口吻重说一遍，内容可以相同，语气要是他本人的。")


def _norm(text: str) -> str:
    return (text or "").strip()


def check_generic_assistant(text: str) -> list[Violation]:
    """检出通用助手腔。任何角色出现这些词都算人设塌陷。"""
    t = _norm(text)
    out: list[Violation] = []
    for phrase in GENERIC_ASSISTANT_PHRASES:
        if phrase in t:
            out.append(Violation(kind="assistant_tone", detail=f"不要用「{phrase}」这种客服话术", excerpt=phrase))
    return out


def check_identity(text: str, card: CharacterCard) -> list[Violation]:
    """检出身份漂移：角色自称成别的东西。"""
    t = _norm(text)
    out: list[Violation] = []
    for phrase in IDENTITY_DRIFT_PHRASES:
        if phrase in t:
            out.append(Violation(kind="identity_drift", detail=f"你是「{card.name}」，不要说「{phrase}」", excerpt=phrase))
    return out


def check_taboos(text: str, card: CharacterCard) -> list[Violation]:
    """命中角色卡里明确禁止的说法：只抽 taboo 里用「」或 "" 包起来的词做硬禁用。"""
    t = _norm(text)
    out: list[Violation] = []
    for taboo in card.taboos:
        for quoted in re.findall(r"[「\"]([^」\"]{2,20})[」\"]", taboo):
            if quoted in t and quoted not in ("", card.name):
                out.append(Violation(kind="taboo", detail=f"不能用「{quoted}」（角色设定里明确禁止）", excerpt=quoted))
    return out


def _signature_fragments(card: CharacterCard) -> set[str]:
    """角色卡显式声明的标志性口癖（不从语料瞎推断，避免「你这」这类噪音误判）。"""
    return {c for c in card.catchphrases if c}


def check_voice_signature(text: str, card: CharacterCard) -> list[Violation]:
    """口癖检查：只在角色卡显式声明了 catchphrases 且回复 ≥25 字时生效。"""
    t = _norm(text)
    if len(t) < 25:
        return []
    signature = _signature_fragments(card)
    if not signature:
        return []
    if any(sig in t for sig in signature):
        return []
    return [Violation(kind="voice_lost",
                      detail=f"这段少了这个角色的标志性说法（{'/'.join(sorted(signature))}）",
                      excerpt="")]


def check_reply(text: str, card: CharacterCard, *, strict_voice: bool = False) -> CheckResult:
    """完整校验。strict_voice=True 时把口癖丢失也算失败。"""
    vs: list[Violation] = []
    vs += check_generic_assistant(text)
    vs += check_identity(text, card)
    vs += check_taboos(text, card)
    if strict_voice:
        vs += check_voice_signature(text, card)
    seen = set()
    deduped: list[Violation] = []
    for v in vs:
        key = (v.kind, v.excerpt)
        if key in seen:
            continue
        seen.add(key)
        deduped.append(v)
    return CheckResult(ok=not deduped, violations=deduped)