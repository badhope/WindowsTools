"""BigRobot Guard —— 从 BigRobot（badhope/bigrobot）移植的群聊护栏插件。

三项功能（均为「单可选」配置）：
1. 乒乓循环护栏：两个机器人互相回复时用确定性规则判停（道别复读 / 回声复读 /
   问题连发 / 秒回连击 / 极短连击 / 昵称即机器人），命中后按 (会话, 对方) 静默，
   静默期写插件存储，重启后仍生效。
2. 拟人发送节流：发送前打字延迟 + 群聊随机最小间隔 + 每群每小时上限（超限静默丢弃）。
3. 注入 / 泄露护栏：输入拦越狱提示词，输出拦 system prompt / 密钥泄露。
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import random
import re
import sys
import time

_PLUGIN_ROOT = os.path.dirname(os.path.abspath(__file__))
if _PLUGIN_ROOT not in sys.path:
    sys.path.insert(0, _PLUGIN_ROOT)

from langbot_plugin.api.definition.plugin import BasePlugin
from langbot_plugin.api.entities.builtin.platform import message as platform_message

from bigrobot_guard_core.guardrail import compile_extra, detect_filter_leak, detect_hard_sensitive
from bigrobot_guard_core.entry_guard import EntryGuard
from bigrobot_guard_core.loop_guard import LoopGuard, reason_label
from bigrobot_guard_core.throttle import (
    DEFAULT_DELAY_CAP,
    DEFAULT_GROUP_HOURLY_CAP,
    DEFAULT_GROUP_MIN_GAP,
    DEFAULT_TYPING_CPS,
    GroupThrottle,
)

logger = logging.getLogger(__name__)

STATE_KEY = "bigrobot_guard_state_v1"

DEFAULT_INJECTION_REPLY = "这个话题就到此为止吧。有别的想聊的，随时开口。"
DEFAULT_OUTPUT_GUARD_REPLY = "这个话题先聊到这吧。"
DEFAULT_SENSITIVE_REPLY = "这话题不在今天的发布会议程里，跳过。换点能聊的，聊吃的、聊技术、聊乐子都行。"
DEFAULT_FILTER_LEAK_REPLY = "这题被风控拦了，换个问法。"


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


def _as_int(value, default: int) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _parse_owner_ids(raw) -> set[str]:
    if not raw:
        return set()
    return {x.strip() for x in re.split(r"[\s,;，；]+", str(raw)) if x.strip()}


def _fmt_duration(seconds: float) -> str:
    s = int(max(0, seconds))
    if s >= 3600:
        return f"{s // 3600} 小时 {(s % 3600) // 60} 分"
    if s >= 60:
        return f"{s // 60} 分 {s % 60} 秒"
    return f"{s} 秒"


class BigRobotGuardPlugin(BasePlugin):
    """群聊护栏插件。状态（静默表、触发史、统计）随插件存储持久化。"""

    def __init__(self):
        super().__init__()
        self.loop_guard = LoopGuard(None)
        self.entry_guard = EntryGuard()
        self.throttle = GroupThrottle(
            min_gap=DEFAULT_GROUP_MIN_GAP,
            hourly_cap=DEFAULT_GROUP_HOURLY_CAP,
        )
        self.rng = random.random
        self.stats: dict[str, int] = {
            "loop_muted": 0,
            "injection_blocked": 0,
            "output_blocked": 0,
            "sensitive_blocked": 0,
            "filter_leak_blocked": 0,
            "hourly_cap_dropped": 0,
            "bot_blocked": 0,
            "flood_dropped": 0,
            "fast_reply_muted": 0,
            "busy_dropped": 0,
            "timeout_fallback": 0,
        }
        self._state_loaded = False
        self._storage_failed = False

        # 配置派生值（sync_config 会刷新）
        self.loop_guard_enabled = True
        self.owner_ids: set[str] = set()
        self.entry_guard_enabled = True
        self.self_qq_id = ""
        self.bot_qq_ids: set[str] = set()
        self.fast_reply_guard_enabled = True
        self.fast_reply_window_s = 3.0
        self.busy_guard_enabled = True
        self.busy_timeout_s = 60.0
        self.busy_cooldown_s = 1.0
        self.timeout_fallback_enabled = False
        self.timeout_fallback_s = 25.0
        self.timeout_fallback_reply = "卡了一下，你再说一遍？"
        self.pending_notice_enabled = True
        self._busy_until: dict[str, float] = {}
        self._busy_seq: dict[str, int] = {}
        self._pending_names: dict[str, list[str]] = {}
        self._watch_tasks: set = set()
        self.humanize_enabled = True
        self.typing_cps = DEFAULT_TYPING_CPS
        self.delay_cap = DEFAULT_DELAY_CAP
        self.injection_guard_enabled = True
        self.injection_reply = DEFAULT_INJECTION_REPLY
        self.output_guard_enabled = True
        self.output_guard_reply = DEFAULT_OUTPUT_GUARD_REPLY
        self.sensitive_guard_enabled = True
        self.sensitive_reply = DEFAULT_SENSITIVE_REPLY
        self.filter_leak_reply = DEFAULT_FILTER_LEAK_REPLY
        self.extra_sensitive_patterns: list[re.Pattern] = []
        self.extra_injection_patterns: list[re.Pattern] = []
        self.extra_output_patterns: list[re.Pattern] = []

    # ------------------------------------------------------------------ lifecycle

    async def initialize(self) -> None:
        # 共享运行时会以空配置初始化，所以这里只做「能读到什么算什么」；
        # 每次事件处理前都会再 sync_config()。
        self.sync_config()

    # ------------------------------------------------------------------ config

    def sync_config(self) -> None:
        cfg = self.get_config() or {}

        self.loop_guard_enabled = _as_bool(cfg.get("loop_guard_enabled"), True)
        mute_minutes = _as_float(cfg.get("loop_mute_minutes"), 30.0)
        self.loop_guard.set_mute_seconds(max(1.0, mute_minutes) * 60.0)
        self.owner_ids = _parse_owner_ids(cfg.get("owner_ids"))

        # 入口闸门：机器人名单 / 群内短时防刷 / 超速回球（机器人互聊入口熔断）
        self.entry_guard_enabled = _as_bool(cfg.get("entry_guard_enabled"), True)
        self.self_qq_id = str(cfg.get("self_qq_id") or "").strip()
        self.bot_qq_ids = _parse_owner_ids(cfg.get("bot_qq_ids"))
        self.entry_guard.window_s = max(1.0, _as_float(cfg.get("burst_window_s"), 10.0))
        self.entry_guard.max_triggers = max(1, _as_int(cfg.get("burst_max_triggers"), 3))
        self.fast_reply_guard_enabled = _as_bool(cfg.get("fast_reply_guard_enabled"), True)
        self.fast_reply_window_s = max(0.2, _as_float(cfg.get("fast_reply_window_s"), 3.0))
        self.busy_guard_enabled = _as_bool(cfg.get("busy_guard_enabled"), True)
        self.busy_timeout_s = max(5.0, _as_float(cfg.get("busy_timeout_s"), 60.0))
        self.busy_cooldown_s = max(0.0, _as_float(cfg.get("busy_cooldown_s"), 1.0))
        self.timeout_fallback_enabled = _as_bool(cfg.get("timeout_fallback_enabled"), False)
        self.timeout_fallback_s = max(0.05, _as_float(cfg.get("timeout_fallback_s"), 25.0))
        self.timeout_fallback_reply = str(cfg.get("timeout_fallback_reply") or "卡了一下，你再说一遍？").strip() or "卡了一下，你再说一遍？"
        self.pending_notice_enabled = _as_bool(cfg.get("pending_notice_enabled"), True)

        self.humanize_enabled = _as_bool(cfg.get("humanize_enabled"), True)
        self.typing_cps = max(1.0, _as_float(cfg.get("typing_cps"), DEFAULT_TYPING_CPS))
        self.delay_cap = max(0.0, _as_float(cfg.get("delay_cap_s"), DEFAULT_DELAY_CAP))
        self.throttle.min_gap = max(0.0, _as_float(cfg.get("group_min_gap_s"), DEFAULT_GROUP_MIN_GAP))
        self.throttle.cap = max(0, _as_int(cfg.get("group_hourly_cap"), DEFAULT_GROUP_HOURLY_CAP))

        self.injection_guard_enabled = _as_bool(cfg.get("injection_guard_enabled"), True)
        self.injection_reply = str(cfg.get("injection_reply") or DEFAULT_INJECTION_REPLY)
        self.output_guard_enabled = _as_bool(cfg.get("output_guard_enabled"), True)
        self.output_guard_reply = str(cfg.get("output_guard_reply") or DEFAULT_OUTPUT_GUARD_REPLY)
        self.sensitive_guard_enabled = _as_bool(cfg.get("sensitive_guard_enabled"), True)
        self.sensitive_reply = str(cfg.get("sensitive_reply") or DEFAULT_SENSITIVE_REPLY)
        self.filter_leak_reply = str(cfg.get("filter_leak_reply") or DEFAULT_FILTER_LEAK_REPLY)
        self.extra_sensitive_patterns = compile_extra(
            str(cfg.get("extra_sensitive_patterns") or "").splitlines()
        )

        self.extra_injection_patterns = compile_extra(
            str(cfg.get("extra_injection_patterns") or "").splitlines()
        )
        self.extra_output_patterns = compile_extra(
            str(cfg.get("extra_output_patterns") or "").splitlines()
        )

    async def ensure_ready(self) -> None:
        """事件处理入口统一调用：刷新配置 + 首次读插件存储。"""
        self.sync_config()
        if not self._state_loaded:
            self._state_loaded = True
            await self.load_state()

    # ------------------------------------------------------------------ storage

    async def load_state(self) -> None:
        try:
            raw = await self.get_plugin_storage(STATE_KEY)
        except Exception as e:  # 权限未授予 / 无 Host（单测）都走这里
            logger.info("bigrobot-guard: no plugin state loaded (%s)", e)
            return
        if not raw:
            return
        try:
            text = raw.decode("utf-8") if isinstance(raw, (bytes, bytearray)) else str(raw)
            data = json.loads(text)
        except Exception:
            logger.warning("bigrobot-guard: plugin state is not valid JSON, ignored")
            return
        if not isinstance(data, dict):
            return
        guard_state = data.get("loop_guard")
        if isinstance(guard_state, dict):
            self.loop_guard.import_state(guard_state)
        stats = data.get("stats")
        if isinstance(stats, dict):
            for k in self.stats:
                if isinstance(stats.get(k), int):
                    self.stats[k] = stats[k]

    async def persist(self, *, force: bool = False) -> None:
        if not force and not self.loop_guard.is_dirty():
            return
        payload = {
            "loop_guard": self.loop_guard.export_state(),
            "stats": self.stats,
        }
        try:
            await self.set_plugin_storage(
                STATE_KEY,
                json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            )
            self.loop_guard.clear_dirty()
            self._storage_failed = False
        except Exception as e:
            first_fail = not self._storage_failed
            self._storage_failed = True
            if first_fail:
                logger.warning(
                    "bigrobot-guard: 保存状态失败（是否未授予 storage.plugin 权限？）: %s", e
                )

    # ------------------------------------------------------------------ ops

    def _busy_key(self, is_group: bool, chat_id: str) -> str:
        return f"{'group' if is_group else 'person'}:{chat_id}"

    def is_busy(self, is_group: bool, chat_id: str, now: float | None = None) -> bool:
        if not self.busy_guard_enabled:
            return False
        t = time.time() if now is None else now
        key = self._busy_key(is_group, chat_id)
        until = self._busy_until.get(key, 0.0)
        if until and until <= t:
            self._busy_until.pop(key, None)
            self._busy_seq[key] = self._busy_seq.get(key, 0) + 1
            return False
        return until > t

    def mark_busy(self, is_group: bool, chat_id: str) -> None:
        key = self._busy_key(is_group, chat_id)
        self._busy_until[key] = time.time() + self.busy_timeout_s
        self._busy_seq[key] = self._busy_seq.get(key, 0) + 1

    def begin_busy(self, is_group: bool, chat_id: str, event_context=None) -> int:
        """放行一条触发后进入忙碌态；超时兜底看门狗在这里挂起。"""
        key = self._busy_key(is_group, chat_id)
        seq = self._busy_seq.get(key, 0) + 1
        self._busy_seq[key] = seq
        self._busy_until[key] = time.time() + self.busy_timeout_s
        if self.timeout_fallback_enabled and event_context is not None:
            try:
                loop = asyncio.get_running_loop()
                task = loop.create_task(self._fallback_watchdog(is_group, chat_id, seq, event_context))
                self._watch_tasks.add(task)
                task.add_done_callback(self._watch_tasks.discard)
            except RuntimeError:
                pass
        return seq

    async def _fallback_watchdog(self, is_group: bool, chat_id: str, seq: int, event_context) -> None:
        try:
            await asyncio.sleep(self.timeout_fallback_s)
        except asyncio.CancelledError:
            return
        key = self._busy_key(is_group, chat_id)
        if self._busy_seq.get(key) != seq:
            return
        if not self.is_busy(is_group, chat_id):
            return
        try:
            await event_context.reply(
                platform_message.MessageChain(
                    [platform_message.Plain(text=self.timeout_fallback_reply)]
                )
            )
        except Exception as e:
            logger.warning("bigrobot-guard: timeout fallback reply failed: %s", e)
            return
        self.stats["timeout_fallback"] = self.stats.get("timeout_fallback", 0) + 1
        self._busy_until.pop(key, None)
        self._busy_seq[key] = self._busy_seq.get(key, 0) + 1
        logger.warning(
            "bigrobot-guard: fallback sent in %s after %.0fs without LLM response",
            chat_id,
            self.timeout_fallback_s,
        )

    def release_busy(self, is_group: bool, chat_id: str, cooldown: float | None = None) -> None:
        key = self._busy_key(is_group, chat_id)
        self._busy_seq[key] = self._busy_seq.get(key, 0) + 1
        cd = self.busy_cooldown_s if cooldown is None else max(0.0, float(cooldown))
        if cd > 0:
            self._busy_until[key] = time.time() + cd
        else:
            self._busy_until.pop(key, None)

    def reset_busy(self) -> None:
        self._busy_until.clear()
        for key in list(self._busy_seq):
            self._busy_seq[key] += 1
        self._pending_names.clear()

    def note_pending_mention(self, is_group: bool, chat_id: str, name: str) -> None:
        if not self.pending_notice_enabled:
            return
        label = str(name or "").strip()
        if not label:
            return
        if len(label) > 16:
            label = label[:16]
        key = self._busy_key(is_group, chat_id)
        names = self._pending_names.setdefault(key, [])
        if label not in names:
            names.append(label)
        if len(names) > 4:
            del names[:-4]

    def take_pending_mentions(self, is_group: bool, chat_id: str) -> list[str]:
        if not self.pending_notice_enabled:
            return []
        return self._pending_names.pop(self._busy_key(is_group, chat_id), [])

    def pending_notice_text(self, names: list[str]) -> str:
        if not names:
            return ""
        shown = "、".join(names[:3])
        more = "等" if len(names) > 3 else ""
        return f"（对了，刚才 {shown}{more} 也点了名，我记着，下回接。）"

    def status_text(self) -> str:
        now = time.time()
        mutes = self.loop_guard.mutes()
        lines = ["群聊护栏（BigRobot Guard）状态"]
        lines.append(
            f"· 乒乓循环护栏：{'开' if self.loop_guard_enabled else '关'}"
            f"（静默中 {len(mutes)} 个，基础 {_fmt_duration(self.loop_guard._mute_s)}）"
        )
        busy_now = [k for k in list(self._busy_until) if self.is_busy(k.startswith("group:"), k.split(":", 1)[-1])]
        lines.append(
            f"· 群忙闸门：{'开' if self.busy_guard_enabled else '关'}（同一群同时只放行 1 条触发，回复完成或 {self.busy_timeout_s:g}s 超时释放；当前占用 {len(busy_now)} 个；"
            f"超时兜底 {'开' if self.timeout_fallback_enabled else '关'} {self.timeout_fallback_s:g}s）"
        )
        if self.entry_guard_enabled:
            lines.append(
                f"· 入口闸门：开（机器人名单 {len(self.bot_qq_ids)} 个，本人 QQ {self.self_qq_id or '未配置'}；"
                f"{self.entry_guard.window_s:g}s 内最多 {self.entry_guard.max_triggers} 次触发；"
                f"超速回球 {'开' if self.fast_reply_guard_enabled else '关'}，窗口 {self.fast_reply_window_s:g}s 内连续 2 次）"
            )
        else:
            lines.append("· 入口闸门：关")
        for m in mutes[:10]:
            chat_id = m["chat"].rsplit(":", 1)[-1]
            lines.append(
                f"  - 群 {chat_id} / 成员 {m['peer']}：{reason_label(m['reason'])}，"
                f"剩余 {_fmt_duration(m['remaining_s'])}（已忽略 {m['drops']} 条）"
            )
        if len(mutes) > 10:
            lines.append(f"  …其余 {len(mutes) - 10} 条省略")
        lines.append(
            f"· 拟人节流：{'开' if self.humanize_enabled else '关'}"
            f"（最小间隔 {self.throttle.min_gap:g}s，每小时上限 {self.throttle.cap or '不限'} 条，"
            f"打字 {self.typing_cps:g} 字/秒，延迟上限 {self.delay_cap:g}s）"
        )
        lines.append(
            f"· 注入护栏：{'开' if self.injection_guard_enabled else '关'}"
            f"；输出泄露护栏：{'开' if self.output_guard_enabled else '关'}"
        )
        lines.append(
            "· 本轮统计：循环静默 {loop_muted} 次 / 注入拦截 {injection_blocked} 次 / "
            "泄露拦截 {output_blocked} 次 / 超频丢弃 {hourly_cap_dropped} 次 / "
            "机器人消息拦截 {bot_blocked} 次 / 群刷屏丢弃 {flood_dropped} 次 / 超速回球静默 {fast_reply_muted} 次 / 群忙丢弃 {busy_dropped} 次".format(**self.stats)
        )
        return "\n".join(lines)

    def unmute_peer(self, target: str | None = None) -> int:
        """解除静默：target 为空或 all/* 时清空全部，否则按对方 ID 解。返回解除条数。"""
        target = (target or "").strip()
        if not target or target.lower() in ("all", "*"):
            mutes = self.loop_guard.mutes()
            for m in mutes:
                self.loop_guard.unmute(m["chat"], m["peer"])
            return len(mutes)
        count = 0
        for m in self.loop_guard.mutes():
            if m["peer"] == target:
                if self.loop_guard.unmute(m["chat"], m["peer"]):
                    count += 1
        return count

    def reset_throttle(self) -> None:
        self.throttle.reset()
        self.stats = {
            "loop_muted": 0,
            "injection_blocked": 0,
            "output_blocked": 0,
            "sensitive_blocked": 0,
            "filter_leak_blocked": 0,
            "hourly_cap_dropped": 0,
            "bot_blocked": 0,
            "flood_dropped": 0,
            "fast_reply_muted": 0,
            "busy_dropped": 0,
            "timeout_fallback": 0,
        }