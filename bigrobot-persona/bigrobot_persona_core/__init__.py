"""bigrobot_persona_core：从 BigRobot 移植的角色卡 / 人设守卫 / 输出质量闸门核心。"""
from .character import CharacterCard, CHARACTER_DIR, card_for_persona, load_all, load_card, render_for
from .character_guard import (
    CheckResult,
    Violation,
    check_generic_assistant,
    check_identity,
    check_reply,
    check_taboos,
    check_voice_signature,
)
from . import ensemble, persona_caps, personas, quality

__all__ = [
    "CharacterCard", "CHARACTER_DIR", "card_for_persona", "load_all", "load_card", "render_for",
    "CheckResult", "Violation", "check_generic_assistant", "check_identity", "check_reply",
    "check_taboos", "check_voice_signature", "ensemble", "persona_caps", "personas", "quality",
]
