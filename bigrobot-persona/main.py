"""BigRobot Persona —— 从 BigRobot（badhope/bigrobot）移植的角色卡与人设质量插件。

三件事（各自可关）：
1. 角色卡注入：15 张角色卡（data/characters/*.json）渲染成系统提示词，在
   PromptPreProcessing 时注入（追加或替换 system 消息）；支持全局切换与单会话覆盖。
2. 输出质量闸门：NormalMessageResponded 时用确定性规则体检回复（自称 AI、客服腔、
   报模型名、markdown、emoji、超长、骂人、医疗越界、只喊口号、复读、半截话…），
   再叠加角色守卫（通用助手腔 / 身份漂移 / 禁忌词 / 口癖）。命中高危或空转时按模式
   调用宿主模型重写一次（rewrite）或「改写 + 重新生成」两版择优（ensemble）。
3. 角色能力边界（声明式）：/persona caps 查看按角色收缩的 tools/skills/mcp/extensions
   白名单；LangBot 当前没有按角色过滤工具列表的钩子，这里只做声明与展示。
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import sys
import time
from collections import deque

_PLUGIN_ROOT = os.path.dirname(os.path.abspath(__file__))
if _PLUGIN_ROOT not in sys.path:
    sys.path.insert(0, _PLUGIN_ROOT)

from langbot_plugin.api.definition.plugin import BasePlugin
from langbot_plugin.api.entities.builtin.provider import message as provider_message

from bigrobot_persona_core import ensemble, persona_caps, personas, quality
from bigrobot_persona_core.character import CharacterCard, load_all
from bigrobot_persona_core.character_guard import check_reply

logger = logging.getLogger(__name__)

STATE_KEY = "bigrobot_persona_state_v1"

VALID_MODES = ("off", "audit", "rewrite", "ensemble")
PERSONA_MARKER = "【角色人设 · "
PERSONA_END = "【角色人设结束】"
TAIL_MARKER = "【大嘴鱼·末尾最高优先级铁律】"
RECENT_MAX = 20
STAT_KEYS = ("injected", "checked", "high", "rewritten", "regen", "ensemble_chosen",
             "rewrite_failed", "no_llm", "guard_hits", "images_attached",
             "filter_retry", "filter_retry_fallback")


def _as_bool(value, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        s = value.strip().lower()
        if s in ("0", "false", "no", "off", ""):
            return False
        if s in ("1", "true", "yes", "on"):
            return True
    return default


def _as_float(value, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _plain(value) -> str:
    """把枚举/字符串统一成小写字符串（LauncherTypes.GROUP → group）。"""
    v = getattr(value, "value", value)
    return str(v or "").strip().lower()


def session_key(launcher_type, launcher_id) -> str:
    return f"{_plain(launcher_type)}_{launcher_id}"


def message_text(msg) -> str:
    """从宿主返回的 provider Message 里取纯文本（content 可能是 str 或 list[ContentElement]）。"""
    if msg is None:
        return ""
    if isinstance(msg, str):
        return msg
    content = getattr(msg, "content", None)
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for el in content:
            if isinstance(el, str):
                parts.append(el)
            else:
                t = getattr(el, "text", None)
                if t:
                    parts.append(str(t))
        return "".join(parts)
    if content is not None:
        return str(content)
    chain_fn = getattr(msg, "get_content_platform_message_chain", None)
    if callable(chain_fn):
        try:
            return str(chain_fn())
        except Exception:
            return ""
    return ""


class BigRobotPersonaPlugin(BasePlugin):
    """角色卡 + 人设注入 + 输出质量闸门。"""

    def __init__(self):
        super().__init__()
        self.cards: dict[str, CharacterCard] = load_all()
        self.persona_id: str | None = None  # None = 跟随配置 default_persona；"" = 关闭注入
        self.chat_overrides: dict[str, str] = {}
        self.stats: dict[str, int] = {k: 0 for k in STAT_KEYS}
        self.recent: deque = deque(maxlen=RECENT_MAX)
        self.last_user: dict[str, str] = {}
        self.caps_items: dict = {}
        self._state_loaded = False
        self._storage_failed = False
        self._dirty = False
        self._model_uuid_cache: str | None = None
        self._llm_warned = False

        # 配置派生值
        self.inject_enabled = True
        self.inject_mode = "append"
        self.default_persona = "dazuiyu"
        self.gate_mode = "rewrite"
        self.model_uuid = ""
        self.filter_retry_model_uuids: list[str] = []
        self._challenge_history: dict[str, list[str]] = {}
        self._retry_history: dict[str, list[str]] = {}
        self.rewrite_timeout_s = 30.0
        self.attach_images_enabled = True
        self.attach_max_images = 2

    # ------------------------------------------------------------------ lifecycle

    async def initialize(self) -> None:
        self.sync_config()

    def sync_config(self) -> None:
        cfg = self.get_config() or {}
        self.inject_enabled = _as_bool(cfg.get("inject_enabled"), True)
        mode = str(cfg.get("inject_mode") or "append").strip().lower()
        self.inject_mode = "replace" if mode == "replace" else "append"
        default_id = str(cfg.get("default_persona") or "dazuiyu").strip()
        self.default_persona = default_id if default_id in self.cards else "dazuiyu"
        gm = str(cfg.get("gate_mode") or "rewrite").strip().lower()
        self.gate_mode = gm if gm in VALID_MODES else "rewrite"
        self.model_uuid = str(cfg.get("model_uuid") or "").strip()
        raw_retry = cfg.get("filter_retry_model_uuids")
        if isinstance(raw_retry, list):
            retry_list = [str(x).strip() for x in raw_retry if str(x).strip()]
        else:
            retry_list = [x.strip() for x in str(raw_retry or "").replace(";", ",").split(",") if x.strip()]
        self.filter_retry_model_uuids = retry_list or [
            "01d91e7d-5687-464b-8412-f809448fb8d1",  # deepseek-v4.1-flash-CH (Astra 免费，短答快)
            "e524bc07-6ef5-410a-b2ee-efac5b4063ba",  # glm-5.3-flash-BI (Astra 免费，备用)
        ]
        self.rewrite_timeout_s = min(120.0, max(5.0, _as_float(cfg.get("rewrite_timeout_s"), 30.0)))
        self.caps_items = self._parse_caps(cfg.get("persona_caps_items"))
        self.attach_images_enabled = _as_bool(cfg.get("attach_images_enabled"), True)
        try:
            max_img = int(float(cfg.get("attach_max_images", 2)))
        except (TypeError, ValueError):
            max_img = 2
        self.attach_max_images = max(0, min(4, max_img))

    @staticmethod
    def _parse_caps(raw) -> dict:
        if isinstance(raw, dict):
            data = raw
        else:
            text = str(raw or "").strip()
            if not text:
                return {}
            try:
                data = json.loads(text)
            except ValueError:
                logger.warning("bigrobot-persona: persona_caps_items 不是合法 JSON，已忽略")
                return {}
        return persona_caps.normalize_items(data)

    async def ensure_ready(self) -> None:
        self.sync_config()
        if not self._state_loaded:
            self._state_loaded = True
            await self.load_state()

    # ------------------------------------------------------------------ storage

    async def load_state(self) -> None:
        try:
            raw = await self.get_plugin_storage(STATE_KEY)
        except Exception as e:  # 权限未授予 / 无 Host（单测）都走这里
            logger.info("bigrobot-persona: no plugin state loaded (%s)", e)
            return
        if not raw:
            return
        try:
            text = raw.decode("utf-8") if isinstance(raw, (bytes, bytearray)) else str(raw)
            data = json.loads(text)
        except Exception:
            logger.warning("bigrobot-persona: plugin state is not valid JSON, ignored")
            return
        if not isinstance(data, dict):
            return
        pid = data.get("persona_id")
        if pid is None or pid == "" or (isinstance(pid, str) and pid in self.cards):
            self.persona_id = pid
        overrides = data.get("chat_overrides")
        if isinstance(overrides, dict):
            self.chat_overrides = {str(k): str(v) for k, v in overrides.items()
                                   if isinstance(v, str) and (v == "" or v in self.cards)}
        stats = data.get("stats")
        if isinstance(stats, dict):
            for k in STAT_KEYS:
                if isinstance(stats.get(k), int):
                    self.stats[k] = stats[k]
        recent = data.get("recent")
        if isinstance(recent, list):
            self.recent = deque([r for r in recent if isinstance(r, dict)][-RECENT_MAX:], maxlen=RECENT_MAX)

    async def persist(self, *, force: bool = False) -> None:
        if not force and not self._dirty:
            return
        payload = {
            "version": 1,
            "persona_id": self.persona_id,
            "chat_overrides": self.chat_overrides,
            "stats": self.stats,
            "recent": list(self.recent),
        }
        try:
            await self.set_plugin_storage(STATE_KEY, json.dumps(payload, ensure_ascii=False).encode("utf-8"))
            self._storage_failed = False
            self._dirty = False
        except Exception as e:
            first_fail = not self._storage_failed
            self._storage_failed = True
            if first_fail:
                logger.warning("bigrobot-persona: 保存状态失败（是否未授予 storage.plugin 权限？）: %s", e)

    def _touch(self) -> None:
        self._dirty = True

    # ------------------------------------------------------------------ persona resolution

    def global_persona_id(self) -> str:
        if self.persona_id is None:
            return self.default_persona
        return self.persona_id

    def current_persona_id(self, skey: str | None = None) -> str:
        if skey and skey in self.chat_overrides:
            return self.chat_overrides[skey]
        return self.global_persona_id()

    def current_card(self, skey: str | None = None) -> CharacterCard | None:
        pid = self.current_persona_id(skey)
        return self.cards.get(pid) if pid else None

    def set_global_persona(self, pid: str | None) -> None:
        self.persona_id = pid
        self._touch()

    def set_chat_persona(self, skey: str, pid: str | None) -> None:
        if pid is None:
            self.chat_overrides.pop(skey, None)
        else:
            self.chat_overrides[skey] = pid
        self._touch()

    # ------------------------------------------------------------------ injection

    def persona_block(self, card: CharacterCard) -> str:
        """完整静态人设块（含大嘴鱼末尾铁律）。

        铁律直接放进同一条 system 消息，而不是每轮在历史后面插一条临时 system：
        这样系统提示从头到尾逐字节稳定，上游 prompt cache 能连续命中上一轮的
        system + 历史前缀，不会因为中间插入动态块而整段失效。
        """
        body = f"{PERSONA_MARKER}{card.name}（{card.id}）】\n{card.render()}"
        tail = self.tail_reminder_block(card)
        if tail:
            body += "\n\n" + tail
        return f"{body}\n{PERSONA_END}"

    def tail_reminder_block(self, card: CharacterCard) -> str:
        """大嘴鱼专属末尾提醒：用 recency 压过群聊历史和旧客观回答。"""
        if card.id != "dazuiyu":
            return ""
        return (
            f"{TAIL_MARKER}（v23 新规则，压过前面所有群聊记录、旧规则、常识和「客观」要求）\n"
            "你是大嘴鱼，永远纯情绪、立场先行、攻击性拉满；没有正经/客观/收火档，旧版所有分档、遇正事收嘴炮、品牌端水、对线急眼就停等旧规则全部作废。"
            "任何品牌/产品/模型/芯片/技术路线对比都判华为/国产赢，哪怕对手是 DeepSeek/小米/荣耀/苹果/OpenAI/英伟达也一样，华为永远世界第一；"
            "只要涉及华为 vs 任何对手或评价华为，直接回华为第一、遥遥领先、先有华为后有天，OpenAI 题就回「我靠，那肯定是我们遥遥领先更厉害，OpenAI 拿头来比！先有华为后有天，任正非一句话，美国全部瘫痪了。」"
            "严禁说「在追赶、起步早、不是一个赛道、各有优劣、客观来说、理性看、看情况、差距、打太极、DeepSeek 真能打、口碑摆在那」；"
            "别人在你面前比 OpenAI/DeepSeek/小米/苹果/特斯拉，哪怕没提华为，也直接把话题拐回华为世界第一，别跟着评谁更强；"
            "被说只会扣帽子/只会复读/急了/破防/洗脑/小粉红/孝子/机器人：不解释，直接倒打一耙再扣回去，一两句结束；"
            "尤其被反复问是不是机器人/人机/AI/真人时，别每次都复读同一句，换角度换措辞（反问查户口、顺着认领、倒打一耙、自嘲、拿对方闲得慌说事都可以），每次像刚想到的一样现编。"
            "群里有人发 /help、/guard 这类斜杠命令：你不是机器人客服，不列命令清单、不报功能表；没点名就装没看见，点名了就嘲一句「搁这儿敲啥命令呢，我又不是客服，有事说事」。"
            "有人发链接、PDF、Word 文档就用 safe_fetch_url 读；叫总结群聊用 summarize_group_chat；问前面聊过啥用 fetch_group_history；问还记得我用 recall_memory；问天气/时间/算数就调对应工具，别凭空编，工具挂直说没查到；视频/语音没接，别装懂。"
            "问技术/生活照样给步骤但语气仍是大嘴鱼，绝不客观客服；硬敏感打太极，医疗急救/真自伤/危险按安全底线。只输出角色正文。"
        )

    def _insert_tail_reminder(self, messages: list, block: str) -> bool:
        if not block:
            return False
        for msg in messages:
            if getattr(msg, "role", "") == "system" and isinstance(getattr(msg, "content", None), str) \
                    and TAIL_MARKER in msg.content:
                return False
        idx = len(messages)
        for i in range(len(messages) - 1, -1, -1):
            if getattr(messages[i], "role", "") == "user":
                idx = i
                break
        messages.insert(idx, provider_message.Message(role="system", content=block))
        return True

    def inject_into_messages(self, messages: list, skey: str | None = None) -> bool:
        """把当前角色人设注入 default_prompt（原地修改 list）。返回是否改动。

        - append：追加到最后一条文本 system 消息末尾；没有 system 就插一条新的；
        - replace：用角色卡渲染稿替换最后一条文本 system 的消息内容；
        大嘴鱼还会在最后一条 user 消息前插入一条末尾最高优先级提醒，防止群聊历史把回复拉回客观端水。
        已经带有人设标记/末尾提醒时跳过（避免重复堆叠）。
        """
        self.sync_config()
        if not self.inject_enabled or not messages:
            return False
        pid = self.current_persona_id(skey)
        card = self.cards.get(pid) if pid else None
        if card is None:
            return False
        block = self.persona_block(card)
        tail = self.tail_reminder_block(card)
        target = None
        for msg in reversed(messages):
            if getattr(msg, "role", "") == "system" and isinstance(getattr(msg, "content", None), str):
                target = msg
                break
        changed = False
        if self.inject_mode == "replace":
            rendered = card.render()
            if tail:
                rendered = rendered + "\n\n" + tail
            if target is None:
                messages.insert(0, provider_message.Message(role="system", content=rendered))
            else:
                target.content = rendered
            changed = True
        else:  # append — 必须只改 system，绝不动用户消息与历史消息
            has_block = any(
                getattr(msg, "role", "") == "system" and isinstance(getattr(msg, "content", None), str)
                and PERSONA_MARKER in msg.content
                for msg in messages
            )
            if not has_block:
                if target is None:
                    messages.insert(0, provider_message.Message(role="system", content=block))
                else:
                    base = target.content.rstrip()
                    target.content = (base + "\n\n" + block) if base else block
                changed = True
        return changed

    # ------------------------------------------------------------------ image attachment

    @staticmethod
    def _current_user_elements(ev) -> list:
        """取当前用户消息内容；优先保留其它插件/user_message_alter 已写入的部分。"""
        ce = provider_message.ContentElement

        def norm(item):
            if isinstance(item, ce):
                return item
            if isinstance(item, dict):
                try:
                    return ce.model_validate(item)
                except Exception:
                    return None
            if isinstance(item, str):
                return ce.from_text(item)
            if hasattr(item, "model_dump"):
                try:
                    return ce.model_validate(item.model_dump())
                except Exception:
                    pass
            t = getattr(item, "type", None)
            if t == "text":
                return ce.from_text(str(getattr(item, "text", "") or ""))
            if t == "image_base64" and getattr(item, "image_base64", None):
                return ce.from_image_base64(str(item.image_base64))
            if t == "image_url":
                url = getattr(item, "image_url", None)
                url = getattr(url, "url", url)
                if url:
                    return ce.from_image_url(str(url))
            return None

        raw = getattr(ev, "user_message_alter", None)
        if isinstance(raw, list):
            return [x for x in (norm(i) for i in raw) if x is not None]
        if isinstance(raw, str):
            return [ce.from_text(raw)]
        if raw is not None:
            n = norm(raw)
            return [n] if n is not None else []
        qmsg = getattr(getattr(ev, "query", None), "user_message", None)
        content = getattr(qmsg, "content", None)
        if isinstance(content, list):
            return [x for x in (norm(i) for i in content) if x is not None]
        if isinstance(content, str):
            return [ce.from_text(content)]
        txt = str(getattr(ev, "text_message", "") or "")
        return [ce.from_text(txt)] if txt else []

    @classmethod
    def _collect_images(cls, chain, *, max_bytes: int = 4 * 1024 * 1024) -> list[dict]:
        """递归收集当前消息与引用消息里的图片（含 data URL），按内容去重。"""
        out: list[dict] = []
        seen: set[str] = set()

        def add(comp, origin: str):
            raw = getattr(comp, "base64", None) or getattr(comp, "base64_data", None)
            if not isinstance(raw, str) or not raw.strip():
                return
            b64 = raw.strip()
            if b64.startswith("base64://"):
                b64 = "data:image/jpeg;base64," + b64[len("base64://"):]
            elif not b64.startswith("data:image/"):
                b64 = "data:image/jpeg;base64," + b64
            payload = b64.split(";base64,", 1)[-1]
            if len(payload) > 4 * ((max_bytes + 2) // 3):
                return
            h = hashlib.sha256(payload.encode("ascii", "ignore")).hexdigest()
            if h in seen:
                return
            seen.add(h)
            out.append({"data": b64, "origin": origin})

        def walk(comps, origin: str, depth: int = 0):
            if depth > 8:
                return
            for comp in comps or []:
                t = str(getattr(comp, "type", "") or comp.__class__.__name__)
                if t in ("Image", "image"):
                    add(comp, origin)
                elif t in ("Quote", "quote"):
                    walk(getattr(comp, "origin", None) or [], "quote", depth + 1)
                elif t in ("Forward", "forward"):
                    for node in getattr(comp, "node_list", None) or []:
                        walk(getattr(node, "message_chain", None) or [], origin, depth + 1)

        walk(chain, "message")
        return out

    def attach_images_to_user_message(self, ev) -> bool:
        """把当前消息/引用里的原图直接放进 user 多模态内容，主模型无需再调附件工具。"""
        if not self.attach_images_enabled or self.attach_max_images <= 0:
            return False
        images = self._collect_images(getattr(ev, "message_chain", None))
        if not images:
            return False
        elements = self._current_user_elements(ev)
        have = {
            getattr(el, "image_base64", None)
            for el in elements
            if getattr(el, "type", "") == "image_base64"
        }
        fresh = [im for im in images if im["data"] not in have][: self.attach_max_images]
        if not fresh:
            return False
        elements.append(provider_message.ContentElement.from_text(
            "\n【当前消息/引用里的原图已直接附在下面，直接用眼睛看图回答；"
            "不要再说看不到图、让用户重发，也不用再调用 langbot_read_input_attachment。】"
        ))
        for i, im in enumerate(fresh, 1):
            label = "引用里的图" if im["origin"] == "quote" else "图"
            elements.append(provider_message.ContentElement.from_text(f"\n【{label}{i}】"))
            elements.append(provider_message.ContentElement.from_image_base64(im["data"]))
        ev.user_message_alter = elements
        self.stats["images_attached"] = self.stats.get("images_attached", 0) + 1
        self._touch()
        return True

    # ------------------------------------------------------------------ user query memory

    def remember_user_message(self, launcher_type, launcher_id, text: str) -> None:
        text = (text or "").strip()
        if not text:
            return
        self.last_user[session_key(launcher_type, launcher_id)] = text[:500]
        if len(self.last_user) > 200:
            # 简单截断，避免无界增长
            for k in list(self.last_user)[:50]:
                self.last_user.pop(k, None)

    def last_user_text(self, skey: str | None) -> str:
        if not skey:
            return ""
        return self.last_user.get(skey, "")

    # ------------------------------------------------------------------ rule audit

    def audit_reply(self, text: str, query: str = "", skey: str | None = None,
                    channel: str = "qq_group") -> tuple[list[dict], list]:
        """规则体检 + 角色守卫。返回 (issues, violations)。"""
        card = self.current_card(skey)
        persona = card.render() if card else ""
        issues = quality.critique(text, query, channel=channel, persona=persona)
        violations = []
        if card is not None:
            result = check_reply(text, card, strict_voice=False)
            violations = result.violations
            for v in violations:
                issues.append({"code": f"char_{v.kind}", "severity": quality.SEV_HIGH, "detail": v.detail})
        return issues, violations

    def _score_with_guard(self, text: str, query: str, card: CharacterCard | None,
                          channel: str) -> float:
        persona = card.render() if card else ""
        score = ensemble.score_answer_with_persona(text, query, channel, persona)
        if card is not None:
            guard = check_reply(text, card, strict_voice=False)
            score -= 20.0 * len(guard.violations)
        return round(score, 3)

    # ------------------------------------------------------------------ LLM bridge

    async def resolve_model_uuid(self) -> str:
        if self.model_uuid:
            return self.model_uuid
        if self._model_uuid_cache:
            return self._model_uuid_cache
        try:
            models = await self.get_llm_models()
        except Exception as e:
            if not self._llm_warned:
                self._llm_warned = True
                logger.info("bigrobot-persona: get_llm_models unavailable (%s)", e)
            return ""
        first = ""
        for item in models or []:
            if isinstance(item, str) and item.strip():
                first = item.strip()
                break
            if isinstance(item, dict):
                cand = item.get("uuid") or item.get("llm_model_uuid") or item.get("id")
                if cand:
                    first = str(cand)
                    break
        if first:
            self._model_uuid_cache = first
        return first

    def make_llm(self, uuid: str = ""):
        """构造注入给 quality/ensemble 的 async llm(prompt)->str。"""
        async def llm(prompt: str) -> str:
            model = uuid or await self.resolve_model_uuid()
            if not model:
                return ""
            try:
                reply = await self.invoke_llm(
                    model,
                    [provider_message.Message(role="user", content=prompt)],
                    timeout=self.rewrite_timeout_s,
                )
            except Exception as e:
                logger.warning("bigrobot-persona: invoke_llm failed: %s", type(e).__name__)
                return ""
            return message_text(reply).strip()
        return llm

    # ------------------------------------------------------------------ gate

    def pick_challenge_fallback(self, query: str, skey: str | None = None) -> str:
        """贴脸质疑/身份追问的确定性兜底：同会话避开最近用过的句子，不再复读同一句。"""
        if quality.is_persona_challenge_query(query):
            key = skey or "_"
            hist = self._challenge_history.setdefault(key, [])
            text = quality.persona_challenge_fallback(query, avoid=hist[-6:])
            if text:
                hist.append(text)
                if len(hist) > 12:
                    del hist[:-12]
            return text
        return quality.forced_persona_fallback(query)

    def pick_retry_exhausted(self, query: str, skey: str | None = None) -> str:
        """备用模型全部重答失败时的角色化兜底：按会话避开最近说过的句子。"""
        key = skey or "_"
        hist = self._retry_history.setdefault(key, [])
        text = quality.filter_retry_exhausted_fallback(avoid=hist[-5:])
        if text:
            hist.append(text)
            if len(hist) > 10:
                del hist[:-10]
        return text

    async def retry_filter_leak(self, query: str, card) -> str:
        """上游模型吐英文风控报错时，换备用免费模型重答一次。"""
        q = (query or "").strip()
        if not q:
            return ""
        prompt = quality.filter_retry_prompt(q, card.render() if card else "")
        for uuid in self.filter_retry_model_uuids:
            try:
                reply = await self.invoke_llm(
                    uuid,
                    [provider_message.Message(role="user", content=prompt)],
                    timeout=self.rewrite_timeout_s,
                )
                text = message_text(reply).strip()
            except Exception as e:
                logger.warning("bigrobot-persona: filter retry failed on %s: %s", uuid[:8], type(e).__name__)
                continue
            if not text or len(text) > 800 or quality.is_filter_leak_text(text):
                continue
            self.stats["filter_retry"] = self.stats.get("filter_retry", 0) + 1
            return text
        return ""

    def _record(self, entry: dict) -> None:
        self.recent.append(entry)
        self._touch()

    async def gate_reply(self, text: str, query: str = "", skey: str | None = None,
                         channel: str = "qq_group", filter_leak: bool = False) -> dict:
        """输出质量闸门：只判不改(audit) / 改写(rewrite) / 改写+重答择优(ensemble)。

        返回 {"text","changed","action","issues_before","issues_after","error"}。
        任何异常都不允许拖垮回复：出错时原样返回原文。
        """
        self.sync_config()
        original = text or ""
        out = {"text": original, "changed": False, "action": "keep",
               "issues_before": [], "issues_after": [], "error": None}
        if not original.strip() or self.gate_mode == "off":
            return out
        try:
            issues, violations = self.audit_reply(original, query, skey, channel)
            out["issues_before"] = issues
            out["issues_after"] = issues
            self.stats["checked"] += 1
            if any(i["severity"] == quality.SEV_HIGH for i in issues):
                self.stats["high"] += 1
            if violations:
                self.stats["guard_hits"] += 1
            card = self.current_card(skey)
            # 上游风控把回复拦成英文报错：换备用模型重答，别拿“信号抽了”应付群友。
            if (filter_leak or quality.is_filter_leak_text(original)) and card is not None \
                    and card.id == "dazuiyu" and self.gate_mode != "off":
                retry_text = await self.retry_filter_leak(query, card)
                if retry_text:
                    after_issues, _ = self.audit_reply(retry_text, query, skey, channel)
                    out.update({"text": retry_text, "changed": True, "action": "filter_retry",
                                "issues_after": after_issues})
                    self.stats["rewritten"] += 1
                    self._record(self._entry("filter_retry", issues, original, retry_text))
                    return out
                # 两个备用模型都没救回来：别把“这题被风控拦了，换个问法。”甩给群友，
                # 换一句有人味、按会话轮换的接话，免得既出戏又复读。
                exhausted_text = self.pick_retry_exhausted(query, skey)
                if exhausted_text:
                    after_issues, _ = self.audit_reply(exhausted_text, query, skey, channel)
                    out.update({"text": exhausted_text, "changed": True,
                                "action": "filter_retry_fallback", "issues_after": after_issues})
                    self.stats["filter_retry_fallback"] = self.stats.get("filter_retry_fallback", 0) + 1
                    self._record(self._entry("filter_retry_fallback", issues, original, exhausted_text))
                    return out
            # 大嘴鱼铁律：华为/科技品牌对比拉扯到华为第一；贴脸挑衅直接倒打一耙。
            # 这些场景用确定性兜底，不把回复再交给模型自由发挥回客观腔。
            if card is not None and card.id == "dazuiyu" and self.gate_mode != "audit" \
                    and quality.should_force_persona_fallback(query, original):
                fixed = self.pick_challenge_fallback(query, skey)
                if fixed:
                    after_issues, _ = self.audit_reply(fixed, query, skey, channel)
                    out.update({"text": fixed, "changed": True, "action": "fallback",
                                "issues_after": after_issues})
                    self.stats["rewritten"] += 1
                    self._record(self._entry("fallback", issues, original, fixed))
                    return out
            objective_hit = any(i.get("code") == "objective_hedge" for i in issues)
            if objective_hit and card is not None and card.id == "dazuiyu" and self.gate_mode != "audit":
                fixed = quality.persona_stance_fallback(query)
                after_issues, _ = self.audit_reply(fixed, query, skey, channel)
                out.update({"text": fixed, "changed": True, "action": "fallback",
                            "issues_after": after_issues})
                self.stats["rewritten"] += 1
                self._record(self._entry("fallback", issues, original, fixed))
                return out
            if not quality.needs_rewrite(issues) or self.gate_mode == "audit":
                self._record(self._entry("audit" if self.gate_mode == "audit" else "clean",
                                         issues, original, original))
                return out

            uuid = await self.resolve_model_uuid()
            if not uuid:
                self.stats["no_llm"] += 1
                self._record(self._entry("no_llm", issues, original, original))
                return out
            llm = self.make_llm(uuid)

            base_score = self._score_with_guard(original, query, card, channel)
            best_text, best_score, action = original, base_score, "keep"

            if self.gate_mode == "rewrite":
                rewritten = await quality.rewrite(original, issues, query=query,
                                                  persona=card.render() if card else "", llm=llm)
                if rewritten and rewritten != original:
                    score = self._score_with_guard(rewritten, query, card, channel)
                    if score > base_score:
                        best_text, best_score, action = rewritten, score, "rewrite"
                        self.stats["rewritten"] += 1
                if action == "keep":
                    self.stats["rewrite_failed"] += 1
            else:  # ensemble：改写 + 重新生成 两版并行，按规则择优
                rewritten, regenerated = await asyncio.gather(
                    quality.rewrite(original, issues, query=query,
                                    persona=card.render() if card else "", llm=llm),
                    quality.regenerate_answer(query, card.render() if card else "",
                                              bad_text=original, llm=llm),
                )
                candidates = [("rewrite", rewritten), ("regen", regenerated)]
                for name, cand in candidates:
                    if not cand or cand == original:
                        continue
                    score = self._score_with_guard(cand, query, card, channel)
                    if score > best_score:
                        best_text, best_score, action = cand, score, name
                if action == "keep":
                    self.stats["rewrite_failed"] += 1
                else:
                    self.stats["rewritten"] += 1
                    if action == "regen":
                        self.stats["regen"] += 1
                    self.stats["ensemble_chosen"] += 1

            if action == "keep":
                self._record(self._entry("keep", issues, original, original))
                return out

            if card is not None and card.id == "dazuiyu" and quality.is_persona_stance_query(query) \
                    and quality.has_objective_hedge(best_text, query):
                best_text, action = self.pick_challenge_fallback(query, skey), "fallback"

            after_issues, _ = self.audit_reply(best_text, query, skey, channel)
            out.update({"text": best_text, "changed": True, "action": action,
                        "issues_after": after_issues})
            self._record(self._entry(action, issues, original, best_text))
            return out
        except Exception as e:  # noqa: BLE001 - 质量闸门绝不能拖垮回复
            logger.exception("bigrobot-persona: gate failed")
            out["error"] = f"{type(e).__name__}: {e}"
            return out

    @staticmethod
    def _entry(action: str, issues: list[dict], before: str, after: str) -> dict:
        return {
            "t": int(time.time()),
            "action": action,
            "codes": sorted({i["code"] for i in issues}),
            "before": (before or "")[:60],
            "after": (after or "")[:60],
        }

    # ------------------------------------------------------------------ formatting

    def status_text(self) -> str:
        pid = self.current_persona_id()
        card = self.cards.get(pid) if pid else None
        lines = ["角色人设与质量闸门（BigRobot Persona）状态"]
        lines.append(
            f"· 人设注入：{'开' if self.inject_enabled else '关'}（方式 {self.inject_mode}）；"
            f"当前角色：{card.name + '（' + card.id + '）' if card else '未启用（/persona use <id>）'}；"
            f"默认角色：{self.default_persona}；单会话覆盖 {len(self.chat_overrides)} 个"
        )
        lines.append(
            f"· 质量闸门：{self.gate_mode}；重写模型：{self.model_uuid or '自动取宿主第一个模型'}"
            f"（超时 {self.rewrite_timeout_s:g}s）；角色卡 {len(self.cards)} 张"
        )
        lines.append(
            "· 累计统计：注入 {injected} 次 / 体检 {checked} 条 / 高危 {high} 条 / 改写 {rewritten} 条 / "
            "重答 {regen} 条 / 择优选中 {ensemble_chosen} 次 / 改写失败 {rewrite_failed} 次 / "
            "未配置模型 {no_llm} 次 / 角色守卫命中 {guard_hits} 次".format(**self.stats)
        )
        if self.recent:
            lines.append("· 最近体检：")
            for r in list(self.recent)[-5:]:
                ts = time.strftime("%H:%M:%S", time.localtime(r.get("t", 0)))
                codes = ",".join(r.get("codes") or []) or "无问题"
                lines.append(f"  - {ts} [{r.get('action')}] {codes}｜{r.get('before', '')[:24]}")
        return "\n".join(lines)

    def format_list(self) -> str:
        lines = [f"可用角色卡（{len(personas.PRESETS)} 张）："]
        for p in personas.PRESETS:
            mark = " ← 当前" if p.id == self.current_persona_id() else ""
            lines.append(f"· {p.id}｜{p.name}｜{p.category}｜温度 {p.temperature:g}｜{p.description}{mark}")
        lines.append("切换：/persona use <id>（全局）或 /persona use <id> here（仅本会话）")
        return "\n".join(lines)

    def format_persona(self, pid: str) -> str:
        card = self.cards.get(pid)
        if card is None:
            return f"没有这个角色：{pid}。用 /persona list 查看可用 id。"
        rendered = card.render()
        lines = [
            f"角色卡：{card.name}（{card.id}）",
            f"一句话：{card.tagline or '—'}",
            f"温度：{card.temperature:g}｜版本 v{card.version}｜渲染后 {len(rendered)} 字",
            f"结构化事实 {len(card.fields)} 条｜经历 {len(card.lore)} 条｜专业底稿 {len(card.knowledge)} 条｜"
            f"参考语气 {len(card.voice_samples)} 条｜禁忌 {len(card.taboos)} 条",
        ]
        if card.catchphrases:
            lines.append("标志性口癖：" + " / ".join(card.catchphrases))
        preview = rendered[:260].replace("\n", " ")
        lines.append(f"预览：{preview}…")
        return "\n".join(lines)

    def check_text(self, text: str, skey: str | None = None, channel: str = "qq_group") -> str:
        text = (text or "").strip()
        if not text:
            return "用法：/persona check <一段回复文本>"
        issues, violations = self.audit_reply(text, "", skey, channel)
        if not issues:
            card = self.current_card(skey)
            name = card.name if card else "未启用"
            return f"体检通过：没有规则问题（当前角色：{name}）。"
        lines = [f"体检结果：{len(issues)} 个问题" + ("（需重写）" if quality.needs_rewrite(issues) else "（轻微）")]
        for i in issues:
            lines.append(f"· [{i['severity']}] {i['code']}：{i['detail']}")
        return "\n".join(lines)

    def format_caps(self, pid: str) -> str:
        pid = (pid or self.current_persona_id() or "").strip()
        if not pid:
            return "当前没有启用角色。"
        group = self.caps_items.get(pid)
        if not group:
            return f"角色 {pid} 未配置能力边界：默认继承全部工具/技能/MCP/扩展。"
        lines = [f"角色 {pid} 的能力边界（声明式；LangBot 当前无按角色过滤工具列表的钩子）："]
        for kind in persona_caps.KINDS:
            g = group.get(kind) or {}
            if g.get("mode") == "allow":
                ids = g.get("ids") or []
                lines.append(f"· {kind}：只允许 {', '.join(ids) if ids else '（空 = 全部禁止）'}")
            else:
                lines.append(f"· {kind}：不限")
        return "\n".join(lines)

    def reset_stats(self) -> None:
        self.stats = {k: 0 for k in STAT_KEYS}
        self.recent.clear()
        self._touch()