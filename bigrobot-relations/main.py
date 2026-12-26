"""BigRobot Relations —— 群友印象与认人记忆插件。

解决的问题：LangBot 的多轮上下文和 LongTermMemory 都是按会话隔离的，机器人知道
「这个群聊过什么」，却不一定分得清「现在跟我说话的是谁、他有什么长期偏好、外号叫什么」。
本插件补上这一层很轻的群友关系记忆：

1. 自动认人：群消息到来时记下群昵称、群名与当前说话人（不存聊天原文）；
2. 印象卡：群友可用 /印象 加/外号/删/清空 管理自己的资料，管理员可维护群备注；
3. 模型工具 remember_peer：用户明确让「记住…」或说出稳定偏好时由模型落库；
4. PromptPreProcessing 时注入一段紧凑的「群友印象」内部参考，让大嘴鱼自然叫出昵称/外号。

隐私与控制：不保存消息正文；备注禁止手机号/身份证/密码等隐私与提示词注入内容；
任何群友都能清空自己的印象卡；状态随插件存储持久化，重启不丢。
"""
from __future__ import annotations

import asyncio
import glob
import json
import logging
import os
import sys
import time
import urllib.error
import urllib.request

_PLUGIN_ROOT = os.path.dirname(os.path.abspath(__file__))
if _PLUGIN_ROOT not in sys.path:
    sys.path.insert(0, _PLUGIN_ROOT)

from langbot_plugin.api.definition.plugin import BasePlugin
from langbot_plugin.api.entities.builtin.provider import message as provider_message

from bigrobot_relations_core.history import (
    HISTORY_LIMIT_MAX,
    format_history_messages,
)
from bigrobot_relations_core.store import (
    MAX_INJECT_CHARS,
    MAX_NOTES,
    MAX_RECENT_MESSAGES,
    RelationsStore,
    _plain,
    _s,
)

logger = logging.getLogger(__name__)

STATE_KEY = "bigrobot_relations_state_v1"
RELATIONS_MARKER = "【群友印象｜内部参考"
PRIVATE_MARKER = "【私聊印象｜内部参考"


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


def _as_int(value, default: int) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _session_identity(session) -> tuple[str, str, bool]:
    """从 provider Session / ExecuteContext.session 取 (scope_id, user_id, is_group)。

    群聊：launcher_id = 群号，sender_id = 发言人；
    私聊：launcher_id = 对方 QQ（与事件注入的 session_key 保持一致，用 launcher_id）。
    """
    lt = _plain(getattr(session, "launcher_type", ""))
    launcher_id = _s(getattr(session, "launcher_id", ""))
    sender_id = _s(getattr(session, "sender_id", ""))
    if lt == "group":
        return launcher_id, (sender_id or launcher_id), True
    uid = launcher_id or sender_id
    return f"person_{uid}", uid, False


class BigRobotRelationsPlugin(BasePlugin):
    """群友印象插件。"""

    def __init__(self):
        super().__init__()
        self.store = RelationsStore()
        self._state_loaded = False
        self._storage_failed = False
        self._dirty = False
        self._pending_flush: asyncio.Task | None = None

        self.inject_enabled = True
        self.auto_learn_names = True
        self.max_other_peers = 6
        self.max_inject_chars = MAX_INJECT_CHARS
        self.max_notes = MAX_NOTES
        self.recent_context_enabled = True
        self.recent_context_max_messages = MAX_RECENT_MESSAGES
        self.history_fetch_enabled = True
        self.history_fetch_max_messages = HISTORY_LIMIT_MAX
        self.history_api_url = ""
        self.history_api_token = ""
        self.onebot_config_dir = os.environ.get(
            "BIGROBOT_ONEBOT_CONFIG_DIR",
            "/opt/bigrobot/napcat/rootfs/app/napcat/config",
        )
        self.bot_ids: set[str] = {"3876137118"}

    # ------------------------------------------------------------------ lifecycle

    async def initialize(self) -> None:
        self.sync_config()

    def sync_config(self) -> None:
        cfg = self.get_config() or {}
        self.inject_enabled = _as_bool(cfg.get("inject_enabled"), True)
        self.auto_learn_names = _as_bool(cfg.get("auto_learn_names"), True)
        self.max_other_peers = max(0, min(12, _as_int(cfg.get("max_other_peers"), 6)))
        self.max_inject_chars = max(300, min(1800, _as_int(cfg.get("max_inject_chars"), MAX_INJECT_CHARS)))
        self.max_notes = max(3, min(MAX_NOTES, _as_int(cfg.get("max_notes"), MAX_NOTES)))
        self.recent_context_enabled = _as_bool(cfg.get("recent_context_enabled"), True)
        self.recent_context_max_messages = max(
            0, min(MAX_RECENT_MESSAGES, _as_int(cfg.get("recent_context_max_messages"), MAX_RECENT_MESSAGES))
        )
        self.history_fetch_enabled = _as_bool(cfg.get("history_fetch_enabled"), True)
        self.history_fetch_max_messages = max(
            1, min(HISTORY_LIMIT_MAX, _as_int(cfg.get("history_fetch_max_messages"), HISTORY_LIMIT_MAX))
        )
        self.history_api_url = str(cfg.get("history_api_url") or "").strip()
        self.history_api_token = str(cfg.get("history_api_token") or "").strip()
        raw_dir = str(cfg.get("onebot_config_dir") or "").strip()
        if raw_dir:
            self.onebot_config_dir = raw_dir
        raw_bots = str(cfg.get("bot_qq_ids") or "3876137118")
        self.bot_ids = {x.strip() for x in raw_bots.replace("，", ",").split(",") if x.strip()}
        if "3876137118" not in self.bot_ids:
            self.bot_ids.add("3876137118")

    async def ensure_ready(self) -> None:
        self.sync_config()
        if self._state_loaded:
            return
        self._state_loaded = True
        await self.load_state()

    # ------------------------------------------------------------------ storage

    async def load_state(self) -> None:
        try:
            raw = await self.get_plugin_storage(STATE_KEY)
        except Exception as e:  # 没授 storage.plugin 或无 Host（单测）
            logger.info("bigrobot-relations: no plugin state loaded (%s)", e)
            return
        if not raw:
            return
        try:
            text = raw.decode("utf-8") if isinstance(raw, (bytes, bytearray)) else str(raw)
            data = json.loads(text)
        except Exception:
            logger.warning("bigrobot-relations: state is not valid JSON, ignored")
            return
        self.store.load_dict(data)

    async def persist(self, *, force: bool = False) -> None:
        if not force and not self._dirty:
            return
        try:
            payload = json.dumps(self.store.to_dict(), ensure_ascii=False).encode("utf-8")
            await self.set_plugin_storage(STATE_KEY, payload)
            self._storage_failed = False
            self._dirty = False
        except Exception as e:
            first_fail = not self._storage_failed
            self._storage_failed = True
            if first_fail:
                logger.warning("bigrobot-relations: 保存状态失败（是否未授予 storage.plugin？）: %s", e)

    def _touch(self) -> None:
        self._dirty = True

    def schedule_persist(self) -> None:
        """普通消息只做合并延迟落盘，避免每条群消息都写一次插件存储。"""
        self._touch()
        try:
            if self._pending_flush is not None and not self._pending_flush.done():
                return
            self._pending_flush = asyncio.create_task(self._debounced_persist())
        except RuntimeError:
            # 没有运行中的事件循环（单测直接调用）时忽略，调用方可手动 persist
            self._pending_flush = None

    async def _debounced_persist(self) -> None:
        try:
            await asyncio.sleep(3.0)
        except asyncio.CancelledError:
            return
        await self.persist()

    # ------------------------------------------------------------------ events

    async def ensure_loaded(self) -> None:
        await self.ensure_ready()

    def record_group_message(self, group_id, user_id, name: str, group_name: str = "") -> None:
        gid, uid = _s(group_id), _s(user_id)
        if not gid or not uid:
            return
        name = _s(name) or f"群友{uid[-4:]}"
        skey = f"group_{gid}"
        if self.auto_learn_names:
            self.store.remember_member(gid, uid, name, group_name=group_name)
        else:
            if group_name:
                self.store._ensure_group(gid, name=group_name)
        self.store.set_last_speaker(skey, uid, name)

    def record_recent_group(self, group_id, user_id, name: str, text: str, *, kind: str = "text") -> bool:
        if not self.recent_context_enabled:
            return False
        ok = self.store.record_recent_message(group_id, user_id, name, text, kind=kind)
        if ok:
            self._touch()
        return ok

    def build_user_context(self, skey: str) -> str:
        """当前轮要附在用户消息尾部的动态上下文（不动 system，保 prompt cache）。"""
        if not self.inject_enabled:
            return ""
        parts: list[str] = []
        rel = self.store.build_injection(
            skey, max_other=self.max_other_peers, max_chars=self.max_inject_chars
        )
        if rel:
            parts.append(rel)
        if self.recent_context_enabled and self.recent_context_max_messages > 0 and skey.startswith("group_"):
            gid = skey[len("group_"):]
            recent = self.store.build_recent_block(
                gid, limit=self.recent_context_max_messages,
            )
            if recent:
                parts.append(recent)
        return "\n\n".join(parts)

    def record_private_message(self, user_id, name: str) -> None:
        uid = _s(user_id)
        if not uid:
            return
        name = _s(name) or f"朋友{uid[-4:]}"
        scope = f"person_{uid}"
        if self.auto_learn_names:
            self.store.remember_member(scope, uid, name)
        self.store.set_last_speaker(scope, uid, name)

    def inject_into_messages(self, messages: list, skey: str | None = None) -> bool:
        self.sync_config()
        if not self.inject_enabled or not messages or not skey:
            return False
        block = self.store.build_injection(
            skey, max_other=self.max_other_peers, max_chars=self.max_inject_chars
        )
        if not block:
            return False
        for msg in messages:
            if getattr(msg, "role", "") == "system" and isinstance(getattr(msg, "content", None), str):
                if RELATIONS_MARKER in msg.content or PRIVATE_MARKER in msg.content:
                    return False
        target = None
        for msg in reversed(messages):
            if getattr(msg, "role", "") == "system" and isinstance(getattr(msg, "content", None), str):
                target = msg
                break
        if target is None:
            messages.insert(0, provider_message.Message(role="system", content=block))
        else:
            base = target.content.rstrip()
            target.content = (base + "\n\n" + block) if base else block
        self.store.stats["injected"] = self.store.stats.get("injected", 0) + 1
        self._touch()
        return True

    # ------------------------------------------------------------------ command operations

    async def add_self_note(self, scope_id, user_id, note: str) -> tuple[bool, str]:
        ok, msg = self.store.add_note(scope_id, user_id, note, max_notes=self.max_notes)
        if ok:
            await self.persist(force=True)
        return ok, msg

    async def add_self_alias(self, scope_id, user_id, alias: str) -> tuple[bool, str]:
        ok, msg = self.store.add_alias(scope_id, user_id, alias)
        if ok:
            await self.persist(force=True)
        return ok, msg

    async def remove_self_note(self, scope_id, user_id, index: int) -> tuple[bool, str]:
        ok, msg = self.store.remove_note(scope_id, user_id, index)
        if ok:
            await self.persist(force=True)
        return ok, msg

    async def clear_self(self, scope_id, user_id) -> bool:
        ok = self.store.clear_member(scope_id, user_id)
        if ok:
            await self.persist(force=True)
        return ok

    async def admin_add_peer_note(self, scope_id, query: str, note: str) -> tuple[bool, str]:
        target = self.store.find_member(scope_id, query)
        if target is None:
            q = _s(query)
            if q.isdigit():
                target = self.store.remember_member(scope_id, q, f"群友{q[-4:]}")
            else:
                return False, f"本群没找到「{query}」。可填 QQ 号或完整群昵称，也可直接填一个 QQ 号先建档。"
        ok, msg = self.store.add_note(scope_id, target["user_id"], note, max_notes=self.max_notes)
        if ok:
            await self.persist(force=True)
        return ok, msg if ok else f"没记上：{msg}"

    async def admin_forget(self, scope_id, query: str) -> bool:
        target = self.store.find_member(scope_id, query)
        if target is None:
            return False
        ok = self.store.forget_member(scope_id, target["user_id"])
        if ok:
            await self.persist(force=True)
        return ok

    # ------------------------------------------------------------------ model tool

    async def remember_peer_tool(self, scope_id, user_id, note: str = "", alias: str = "") -> str:
        note = _s(note)
        alias = _s(alias)
        if not note and not alias:
            return json.dumps({"ok": False, "error": "note 和 alias 不能都为空"}, ensure_ascii=False)
        result: dict = {"ok": False}
        errors: list[str] = []
        saved_note = False
        saved_alias = False
        if note:
            ok, msg = self.store.add_note(scope_id, user_id, note, max_notes=self.max_notes)
            if ok:
                saved_note = True
                result["note"] = msg
            elif msg == "这句已经记过了":
                saved_note = True
                result["note"] = "already_remembered"
            else:
                errors.append(f"note: {msg}")
        if alias:
            ok, msg = self.store.add_alias(scope_id, user_id, alias)
            if ok:
                saved_alias = True
                result["alias"] = msg
            elif msg in ("这个外号已经记过了", "这就是你现在的群昵称"):
                saved_alias = True
                result["alias"] = "already_remembered"
            else:
                errors.append(f"alias: {msg}")
        if saved_note or saved_alias:
            await self.persist(force=True)
            result["ok"] = True
            result["scope"] = "当前说话人"
        if errors:
            result["error"] = "；".join(errors)
        if not result["ok"] and "error" not in result:
            result["error"] = "没记住"
        return json.dumps(result, ensure_ascii=False)

    # ------------------------------------------------------------------ on-demand history

    def _resolve_onebot_http(self) -> tuple[str, str]:
        if self.history_api_url:
            return self.history_api_url.rstrip("/"), self.history_api_token
        patterns = [
            os.path.join(self.onebot_config_dir, f"onebot11_{bid}.json") for bid in sorted(self.bot_ids)
        ] + [
            os.path.join(self.onebot_config_dir, "onebot11_*.json"),
            os.path.join(self.onebot_config_dir, "onebot11.json"),
        ]
        seen: set[str] = set()
        for pattern in patterns:
            for path in sorted(glob.glob(pattern)):
                if path in seen or not os.path.isfile(path):
                    continue
                seen.add(path)
                try:
                    data = json.load(open(path, encoding="utf-8"))
                except Exception:
                    continue
                servers = ((data.get("network") or {}).get("httpServers") or [])
                for srv in servers:
                    if not isinstance(srv, dict) or not srv.get("enable", True):
                        continue
                    host = str(srv.get("host") or "127.0.0.1").strip()
                    if host in ("0.0.0.0", "::", "[::]"):
                        host = "127.0.0.1"
                    port = _as_int(srv.get("port"), 3000)
                    if port <= 0:
                        continue
                    return f"http://{host}:{port}", str(srv.get("token") or "")
        raise RuntimeError("找不到可用的 NapCat OneBot HTTP 配置")

    def _fetch_group_history_sync(self, group_id: str, count: int) -> dict:
        url, token = self._resolve_onebot_http()
        endpoint = url + "/get_group_msg_history"
        body = json.dumps({"group_id": int(group_id), "count": int(count)}).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = "Bearer " + token
        req = urllib.request.Request(endpoint, data=body, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=12) as resp:
                raw = resp.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            raise RuntimeError(f"OneBot HTTP {exc.code}") from exc
        except Exception as exc:
            raise RuntimeError(f"{type(exc).__name__}: {exc}") from exc
        try:
            res = json.loads(raw)
        except Exception as exc:
            raise RuntimeError("OneBot 返回不是 JSON") from exc
        if not isinstance(res, dict) or res.get("retcode") not in (0, "0", None):
            if isinstance(res, dict):
                msg = res.get("message") or res.get("wording") or ""
                code = res.get("retcode")
            else:
                msg, code = "", ""
            raise RuntimeError(f"OneBot 返回错误：{str(msg)[:120] or code}")
        data = res.get("data")
        messages = data.get("messages") if isinstance(data, dict) else data
        if not isinstance(messages, list):
            messages = []
        lines = format_history_messages(messages, self.bot_ids, limit=count)
        return {
            "ok": True,
            "group_id": group_id,
            "count": len(lines),
            "messages": "\n".join(lines),
        }

    async def fetch_group_history_tool(self, group_id, count=None) -> str:
        self.sync_config()
        if not self.history_fetch_enabled:
            return json.dumps({"ok": False, "error": "按需拉取群聊记录已关闭"}, ensure_ascii=False)
        gid = _s(group_id)
        if not gid.isdigit():
            return json.dumps({"ok": False, "error": "只能在群聊里拉取群消息"}, ensure_ascii=False)
        n = _as_int(count, self.history_fetch_max_messages)
        n = max(1, min(self.history_fetch_max_messages, n))
        try:
            result = await asyncio.to_thread(self._fetch_group_history_sync, gid, n)
        except Exception as exc:  # noqa: BLE001
            return json.dumps(
                {"ok": False, "error": f"拉取群聊记录失败：{str(exc)[:160]}"},
                ensure_ascii=False,
            )
        if not result.get("count"):
            result["hint"] = "最近没有拉到可读的群聊消息（可能都是图片/敏感内容或没有新消息）"
        return json.dumps(result, ensure_ascii=False)

    # ------------------------------------------------------------------ status

    def status_line(self) -> str:
        return self.store.status_line()

    def status_text(self) -> str:
        self.sync_config()
        return "\n".join([
            "BigRobot Relations｜群友印象",
            self.store.status_line(),
            f"注入：{'开' if self.inject_enabled else '关'}；自动记群昵称：{'开' if self.auto_learn_names else '关'}；"
            f"最近群聊背景：{'开' if self.recent_context_enabled else '关'}（最近 {self.recent_context_max_messages} 条）；"
            f"按需拉取历史：{'开' if self.history_fetch_enabled else '关'}（最多 {self.history_fetch_max_messages} 条）；"
            f"同群展示上限：{self.max_other_peers} 人；单条注入上限：{self.max_inject_chars} 字",
            "群友命令：/印象、/印象 加 <内容>、/印象 外号 <外号>、/印象 删 <序号>、/印象 清空",
            "管理员：/印象 名单、/印象 给 <QQ或群昵称> <内容>、/印象 群加 <内容>、/印象 群删 <序号>、/印象 忘 <QQ或群昵称>",
        ])