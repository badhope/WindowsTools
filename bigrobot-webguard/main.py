"""BigRobot WebGuard —— 从 BigRobot（badhope/bigrobot）移植的 SSRF 安全网页抓取插件。

提供 `safe_fetch_url` 工具（LLM 可调）与 `/webguard` 管理命令：
- 只允许 http/https 公网地址，解析出的每个 IP 都必须是公网地址；
- 云元数据地址（169.254.169.254 / 100.100.100.200 / fd00:ec2::254…）单独拉黑；
- 重定向逐跳复查（最多 N 跳），跳到内网/元数据地址立即中止；
- 流式读取、响应体硬上限、只抓文本类内容、超时兜底。
"""
from __future__ import annotations

import json
import logging
import os
import sys

_PLUGIN_ROOT = os.path.dirname(os.path.abspath(__file__))
if _PLUGIN_ROOT not in sys.path:
    sys.path.insert(0, _PLUGIN_ROOT)

from langbot_plugin.api.definition.plugin import BasePlugin

from bigrobot_webguard_core import url_guard
from bigrobot_webguard_core.fetcher import (
    MAX_CHARS,
    MIN_CHARS,
    safe_fetch,
    search_web,
)
from bigrobot_webguard_core.url_guard import MAX_BYTES, MAX_REDIRECTS

logger = logging.getLogger(__name__)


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


def _as_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(float(value))
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, n))


def _as_float(value, default: float, lo: float, hi: float) -> float:
    try:
        n = float(value)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, n))


class BigRobotWebguardPlugin(BasePlugin):
    def __init__(self):
        super().__init__()
        self.tool_enabled = True
        self.search_enabled = True
        self.search_results = 5
        self.max_chars = 2000
        self.max_bytes = MAX_BYTES
        self.max_redirects = MAX_REDIRECTS
        self.timeout_s = 15.0

    async def initialize(self) -> None:
        self.sync_config()

    def sync_config(self) -> None:
        cfg = self.get_config() or {}
        self.tool_enabled = _as_bool(cfg.get("tool_enabled"), True)
        self.search_enabled = _as_bool(cfg.get("search_enabled"), True)
        self.search_results = _as_int(cfg.get("search_results"), 5, 3, 8)
        self.max_chars = _as_int(cfg.get("max_chars"), 2000, MIN_CHARS, MAX_CHARS)
        self.max_bytes = _as_int(cfg.get("max_bytes"), MAX_BYTES, 10_000, 5_000_000)
        self.max_redirects = _as_int(cfg.get("max_redirects"), MAX_REDIRECTS, 0, 5)
        self.timeout_s = _as_float(cfg.get("timeout_s"), 15.0, 3.0, 30.0)

    async def ensure_ready(self) -> None:
        self.sync_config()

    async def run_fetch(self, url: str, max_chars=None) -> str:
        """工具与命令共用入口：返回 JSON 字符串。"""
        await self.ensure_ready()
        if not self.tool_enabled:
            return json.dumps({"ok": False, "error": "网页抓取已在插件配置中关闭"}, ensure_ascii=False)
        limit = self.max_chars
        if max_chars not in (None, ""):
            limit = _as_int(max_chars, self.max_chars, MIN_CHARS, self.max_chars)
        result = await safe_fetch(
            str(url or ""),
            max_chars=limit,
            max_bytes=self.max_bytes,
            max_redirects=self.max_redirects,
            timeout_s=self.timeout_s,
        )
        return json.dumps(result, ensure_ascii=False, default=str)

    async def run_search(self, query: str, limit=None) -> str:
        """联网搜索入口：返回 JSON 字符串。"""
        await self.ensure_ready()
        if not self.search_enabled:
            return json.dumps({"ok": False, "error": "联网搜索已在插件配置中关闭"}, ensure_ascii=False)
        n = self.search_results if limit in (None, "") else _as_int(limit, self.search_results, 3, 8)
        result = await search_web(str(query or ""), limit=n, timeout_s=self.timeout_s)
        return json.dumps(result, ensure_ascii=False, default=str)

    def status_text(self) -> str:
        return "\n".join([
            "网页安全抓取与联网搜索（BigRobot WebGuard）状态",
            f"· 抓取工具：{'开' if self.tool_enabled else '关'}；联网搜索：{'开' if self.search_enabled else '关'}"
            f"（每次 {self.search_results} 条）",
            f"· 单次最多返回 {self.max_chars} 字；响应体上限 {self.max_bytes / 1_000_000:.1f} MB；"
            f"最多 {self.max_redirects} 跳重定向；超时 {self.timeout_s:g}s",
            "· 防护：仅 http/https 公网地址（逐个 IP 校验）、云元数据地址拉黑、重定向逐跳复查、支持网页/PDF/Word/纯文本",
        ])