"""BigRobot Emotes —— 从 BigRobot（badhope/bigrobot）移植的 QQ 表情 / 梗图库插件。

三件事：
1. 表情净化：模型写的 [表情:得意] / [得意] / emoji / markdown 统一翻成 QQ 原生表情组件
   （LangBot `platform_message.Face`）与纯文本，绝不把标记原文或 CQ 码发出去；
2. 梗图库：[表情包:关键词] 从收藏库里按「原词 > 同义词」匹配挑一张真图（Image 组件），
   没命中就删掉标记、不随机甩图；库存在插件 KV 里，可从 BigRobot 旧 index/tags 导入；
3. 拟人分段：长回复按句子拆成最多 N 条连发（后续气泡在首条之后按间隔补发）。
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import random
import re
import sys
from typing import Optional

_PLUGIN_ROOT = os.path.dirname(os.path.abspath(__file__))
if _PLUGIN_ROOT not in sys.path:
    sys.path.insert(0, _PLUGIN_ROOT)

from langbot_plugin.api.definition.plugin import BasePlugin
from langbot_plugin.api.entities.builtin.platform import message as platform_message

from bigrobot_emotes_core.chain import build_chains, chain_text
from bigrobot_emotes_core.emote_lib import EmoteLib
from bigrobot_emotes_core.faces import render as render_text

logger = logging.getLogger(__name__)

STATE_KEY = "bigrobot_emotes_state_v1"
DEFAULT_STATS = {"rendered": 0, "faces": 0, "images": 0, "emote_rounds": 0, "split_extra": 0}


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


class BigRobotEmotesPlugin(BasePlugin):
    def __init__(self):
        super().__init__()
        self.library = EmoteLib()
        self.stats: dict[str, int] = dict(DEFAULT_STATS)
        self._state_loaded = False
        self._storage_failed = False
        self._tasks: set = set()

        self.tool_enabled = True
        self.render_enabled = True
        self.prompt_hint_enabled = True
        self.split_enabled = True
        self.split_max_chars = 90
        self.split_max_parts = 3
        self.split_interval_s = 1.2
        self.auto_laugh_enabled = True
        self.auto_laugh_prob = 0.28
        self.emote_dir = ""
        self._last_queries: dict[str, str] = {}

    # ------------------------------------------------------------------ lifecycle

    async def initialize(self) -> None:
        self.sync_config()

    def sync_config(self) -> None:
        cfg = self.get_config() or {}
        self.tool_enabled = _as_bool(cfg.get("tool_enabled"), True)
        self.render_enabled = _as_bool(cfg.get("render_enabled"), True)
        self.prompt_hint_enabled = _as_bool(cfg.get("prompt_hint_enabled"), True)
        self.split_enabled = _as_bool(cfg.get("split_enabled"), True)
        self.split_max_chars = _as_int(cfg.get("split_max_chars"), 90, 20, 500)
        self.split_max_parts = _as_int(cfg.get("split_max_parts"), 3, 1, 5)
        self.split_interval_s = _as_float(cfg.get("split_interval_s"), 1.2, 0.0, 10.0)
        self.auto_laugh_enabled = _as_bool(cfg.get("auto_laugh_enabled"), True)
        self.auto_laugh_prob = _as_float(cfg.get("auto_laugh_prob"), 0.28, 0.0, 1.0)
        self.emote_dir = str(cfg.get("emote_dir") or "").strip()
        self.library.base_dir = self.emote_dir
        self.library.max_items = _as_int(cfg.get("max_emotes"), 120, 1, 300)

    async def ensure_ready(self) -> None:
        self.sync_config()
        if not self._state_loaded:
            self._state_loaded = True
            await self.load_state()

    # ------------------------------------------------------------------ storage

    async def load_state(self) -> None:
        try:
            raw = await self.get_plugin_storage(STATE_KEY)
        except Exception as e:  # 权限未授予 / 无 Host（单测）
            logger.info("bigrobot-emotes: no plugin state loaded (%s)", e)
            return
        if not raw:
            return
        try:
            text = raw.decode("utf-8") if isinstance(raw, (bytes, bytearray)) else str(raw)
            data = json.loads(text)
        except Exception:
            logger.warning("bigrobot-emotes: plugin state is not valid JSON, ignored")
            return
        if not isinstance(data, dict):
            return
        self.library.load(data.get("library") if isinstance(data.get("library"), dict) else None)
        stats = data.get("stats")
        if isinstance(stats, dict):
            for k in DEFAULT_STATS:
                if isinstance(stats.get(k), int):
                    self.stats[k] = stats[k]

    async def persist(self, *, force: bool = False) -> None:
        payload = {"library": self.library.export(), "stats": self.stats}
        try:
            await self.set_plugin_storage(
                STATE_KEY, json.dumps(payload, ensure_ascii=False).encode("utf-8")
            )
            self._storage_failed = False
        except Exception as e:
            first_fail = not self._storage_failed
            self._storage_failed = True
            if first_fail:
                logger.warning(
                    "bigrobot-emotes: 保存状态失败（是否未授予 storage.plugin 权限？）: %s", e
                )

    # ------------------------------------------------------------------ reply pipeline

    def build_reply(self, text: str) -> list:
        """回复文本 → [MessageChain, ...]；render_enabled 关闭时返回单条纯文本链。"""
        if not self.render_enabled:
            plain = (text or "").strip()
            if not plain:
                return []
            return [platform_message.MessageChain([platform_message.Plain(text=plain)])]
        return build_chains(
            text,
            self.library,
            split=self.split_enabled,
            max_chunk=self.split_max_chars,
            max_parts=self.split_max_parts,
        )

    def record_sent(self, chains: list, original_text: str = "") -> None:
        self.stats["rendered"] = self.stats.get("rendered", 0) + 1
        faces = 0
        images = 0
        for chain in chains:
            for comp in chain or []:
                if isinstance(comp, platform_message.Face):
                    faces += 1
                elif isinstance(comp, platform_message.Image):
                    images += 1
        self.stats["faces"] = self.stats.get("faces", 0) + faces
        self.stats["images"] = self.stats.get("images", 0) + images
        if "[表情包" in (original_text or ""):
            self.stats["emote_rounds"] = self.stats.get("emote_rounds", 0) + 1
        if len(chains) > 1:
            self.stats["split_extra"] = self.stats.get("split_extra", 0) + len(chains) - 1

    def spawn_extra_parts(self, context, chains: list) -> None:
        """把分段后的后续气泡排进后台任务（首条由 LangBot 管线发出，随后按间隔补发）。"""
        if not chains:
            return
        try:
            loop = asyncio.get_running_loop()
            task = loop.create_task(self._deliver_parts(context, list(chains)))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)
        except RuntimeError:
            logger.warning("bigrobot-emotes: no running loop, extra parts dropped")

    async def _deliver_parts(self, context, chains: list) -> None:
        try:
            for chain in chains:
                if self.split_interval_s > 0:
                    # 固定 0.9s 一条气泡太像机器，加随机停顿，模拟人打完再发下一条
                    await asyncio.sleep(self.split_interval_s + random.uniform(0.35, 1.6))
                await context.reply(chain)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("bigrobot-emotes: failed to deliver extra reply part")

    # ------------------------------------------------------------------ emote search

    def search_payload(self, keyword: str) -> dict:
        result = self.library.search(keyword)
        kw = (keyword or "").strip()
        labels = result["labels"]
        if result["count"] == 0 and not result["empty"]:
            note = f"库里没有「{kw}」，现有：{'；'.join(labels) if labels else '（没有可发送的图片）'}"
        elif result["empty"]:
            note = "收藏库里还没有可发送的图片（表情包）。"
        elif not kw:
            note = "库里有这些：" + "；".join(labels)
        elif result["matched"]:
            note = f"匹配「{kw}」的有：" + "；".join(labels)
        else:
            note = "库里有这些（按情绪/主体检索更准）：" + "；".join(labels)
        if result["unsendable"]:
            note += f"（另有 {result['unsendable']} 个商城表情 mface，LangBot 无法原样发送，已忽略）"
        return {
            "count": result["count"],
            "matched": result["matched"],
            "note": note,
            "labels": labels,
            "hint": "要真发出去就在回复里写 [表情包:<关键词>]，插件会从库里挑一张真图发；不要只描述表情，也不要贴本地路径。",
            "unsendable": result["unsendable"],
            "total_sendable": result["total"],
        }

    async def run_emote_search(self, keyword: str) -> str:
        """LLM 工具入口：检索表情包收藏库，返回 JSON 字符串。"""
        await self.ensure_ready()
        return self.search_emote_json(keyword)

    def search_emote_json(self, keyword: str) -> str:
        if not self.tool_enabled:
            return json.dumps({"ok": False, "error": "表情包检索工具已在插件配置中关闭"}, ensure_ascii=False)
        payload = self.search_payload(keyword)
        return json.dumps({"ok": True, "keyword": (keyword or "").strip(), **payload}, ensure_ascii=False)

    # 判断是不是技术/正经求助类提问：这类回答不自动塞大笑图，避免显得轻浮。
    _TASK_QUERY_RE = re.compile(
        r"部署|命令|配置|代码|报错|异常|traceback|安装|插件|重启|端口|接口|\bapi\b|sql|数据库|脚本|"
        r"教程|怎么实现|如何解决|原理|文档|手册|翻译|论文|作业|法律|合同|医疗|症状|急救|"
        r"医院|吃药|疼|难受|不舒服|自杀|轻生|抑郁|报警|违法|毒品",
        re.I,
    )
    _SERIOUS_RE = re.compile(
        r"自杀|轻生|抑郁|医院|急救|报警|违法|毒品|去世|病危|绝症|遗书|不想活",
        re.I,
    )

    def remember_query(self, event) -> None:
        """在 PromptPreProcessing 记下当前用户问题，供回复阶段判断是否适合自动配奶蛙大笑。"""
        session_name = str(getattr(event, "session_name", "") or "")
        if not session_name:
            return
        query = ""
        try:
            msgs = list(getattr(event, "prompt", None) or [])
        except Exception:
            msgs = []
        for msg in reversed(msgs):
            if getattr(msg, "role", "") != "user":
                continue
            content = getattr(msg, "content", "")
            if isinstance(content, str):
                query = content
            elif isinstance(content, list):
                parts = []
                for part in content:
                    if isinstance(part, str):
                        parts.append(part)
                    else:
                        t = getattr(part, "text", None) or getattr(part, "thinking", None)
                        if isinstance(t, str):
                            parts.append(t)
                query = " ".join(parts)
            break
        query = query[:500]
        # PromptPreProcessing 用 session_name，回复阶段通常用 launcher_type_launcher_id；
        # 两个键都记上，避免 session_name 与 launcher key 不一致时拿不到用户问题。
        keys = {session_name}
        lt = str(getattr(event, "launcher_type", "") or "")
        lid = str(getattr(event, "launcher_id", "") or "")
        if lt and lid:
            keys.add(f"{lt}_{lid}")
        for key in keys:
            self._last_queries[key] = query
        if len(self._last_queries) > 200:
            for key in list(self._last_queries)[:100]:
                self._last_queries.pop(key, None)

    def maybe_auto_laugh(self, event, text: str) -> str:
        """高概率给日常闲聊补一张奶蛙捧腹大笑；技术/正经求助与已有图片的回复不打扰。"""
        if not self.auto_laugh_enabled or not self.library.items:
            return text
        out = text or ""
        if any(m in out for m in ("[表情包", "[CQ:image", "[图片:", "[图片：")):
            return out
        if len(out) > 260 or "```" in out:
            return out
        if self._SERIOUS_RE.search(out):
            return out
        lt = str(getattr(event, "launcher_type", "") or "")
        lid = str(getattr(event, "launcher_id", "") or "")
        query = self._last_queries.get(f"{lt}_{lid}", "") if lt and lid else ""
        if query and self._TASK_QUERY_RE.search(query):
            return out
        prob = self.auto_laugh_prob
        if re.search(r"哈哈|笑死|笑麻|笑出声|小场面|不是我吹|遥遥领先|就这|绷不住|绷|乐子|离谱|小丑|典|孝|急|你急|破防|赢|麻|蚌", out):
            prob = min(0.98, prob + 0.13)
        if random.random() >= prob:
            return out
        return out.rstrip() + " [表情包:捧腹大笑]"

    def preprocess_hint(self) -> str:
        """给 PromptPreProcessing 用：告诉模型可用的表情标记语法，并鼓励高频使用奶蛙大笑。"""
        core_count = sum(
            1 for it in self.library.items
            if it.get("kind") == "image" and (
                "捧腹大笑" in str(self.library.label(it))
                or "捧腹大笑" in str(self.library.tags.get(str(it.get("data") or "")) or "")
            )
        )
        return (
            "\n\n【表情与梗图】回复里可以用 `[表情:名字]` 插入 QQ 原生小黄脸（如 [表情:得意]、[表情:吃瓜]、"
            "[表情:让我想想]），或直接写 emoji，系统会自动换成 QQ 表情；"
            f"收藏库里有 {self.library.stats()['image']} 张可发送的梗图（其中奶蛙大笑/捧腹系列 {core_count} 张），"
            "可用 [表情包:关键词] 让系统挑一张发。"
            "\n【奶蛙捧腹大笑·招牌反应】群里闲聊、接梗、被逗笑、吐槽、损人、吹牛收尾、看乐子时，"
            "合适再偶尔配一张奶蛙捧腹大笑图，大约每 3-4 条日常闲聊一次，别每条都发，也别老撞同一张；"
            "对方明确要表情包或接梗特别贴切时再配；"
            "想发时在句尾写 [表情包:捧腹大笑]（系统会随机挑一张奶蛙捧腹大笑图，不用先查工具）；"
            "看对方破防可写 [表情包:你已急哭]，聊学校/川大/学历写 [表情包:川大]，抽象笑到变形写 [表情包:对称]，"
            "看到离谱内容笑出声写 [表情包:看小熊]、[表情包:狂笑]、[表情包:缺德笑]、[表情包:幸灾乐祸]、[表情包:憋笑]；"
            "也可用：嘲讽、无语、滑稽、流汗黄豆、狗头保命、熊猫头；"
            "注意发的是奶蛙，不是奶龙；正常技术/医疗/求助长答不要强行配。"
            "不要输出 markdown 星号/井号、不要写 CQ 码、不要贴图片路径；没把握的表情名不要用。"
        )

    # ------------------------------------------------------------------ ops text

    def status_text(self) -> str:
        st = self.library.stats()
        lines = [
            "表情与梗图（BigRobot Emotes）状态",
            f"· 渲染开关：{'开' if self.render_enabled else '关'}"
            f"（[表情:名]/emoji → QQ 表情；markdown 净化）；LLM 表情检索工具：{'开' if self.tool_enabled else '关'}",
            f"· 拟人分段：{'开' if self.split_enabled else '关'}"
            f"（每段 ≤{self.split_max_chars} 字，最多 {self.split_max_parts} 条，间隔 {self.split_interval_s:g}s）",
            f"· 梗图库：共 {st['total']} 条（可发送图片 {st['image']} / 商城表情 mface {st['mface']} 不可发送）"
            f"，容量 {st['max_items']}，标签 {st['tags']} 个"
            + (f"，素材目录 {self.emote_dir}" if self.emote_dir else "，未配置素材目录（相对路径无法读取）"),
            "· 本轮统计：渲染 {rendered} 次 / 表情 {faces} 个 / 图片 {images} 张 / 表情包回合 {emote_rounds} 次 / 分段补发 {split_extra} 条".format(**self.stats),
        ]
        return "\n".join(lines)

    def format_list(self, limit: int = 20) -> str:
        if not self.library.items:
            return "梗图库是空的。用 /emote add <关键词> <图片URL或本地路径> 添加，或 /emote import <index.json> 导入 BigRobot 旧库。"
        lines = [f"梗图库（共 {len(self.library.items)} 条，列出前 {min(limit, len(self.library.items))} 条）："]
        for idx, it in enumerate(self.library.items[:limit], start=1):
            fl = "可发送" if it["kind"] == "image" else "mface 不可发送"
            lines.append(f"{idx}. [{fl}] {self.library.label(it)} | {it['kind']} | {str(it['data'])[:80]}")
        return "\n".join(lines)

    def add_from_command(self, keyword: str, target: str) -> str:
        keyword = (keyword or "").strip()
        target = (target or "").strip()
        if not keyword or not target:
            return "用法：/emote add <关键词> <图片URL 或 本地路径>"
        if not target.lower().startswith(("http://", "https://", "base64://")):
            path = self.library.local_path(target)
            if not os.path.isabs(path) and not self.emote_dir:
                return "相对路径需要先在插件配置里填写 emote_dir（素材目录），或改用绝对路径 / 图片 URL。"
            if not os.path.isfile(path):
                return f"找不到本地文件：{path}"
        ok, err = self.library.add("image", keyword, target)
        if not ok:
            return f"没有添加：{err}"
        self.library.set_tag(target, keyword)
        return f"已添加梗图「{keyword}」到收藏库（当前 {len(self.library.items)} 条，可发送 {self.library.stats()['image']} 张）。"

    def import_from_files(self, index_path: str, tags_path: str = "") -> str:
        index_path = (index_path or "").strip()
        if not index_path:
            return "用法：/emote import <index.json 路径> [tags.json 路径]"
        try:
            with open(os.path.expanduser(index_path), encoding="utf-8") as f:
                data = json.load(f)
        except Exception as e:
            return f"读取索引失败：{type(e).__name__}: {e}"
        if isinstance(data, dict):
            raw_items = data.get("items") or data.get("emotes") or []
        elif isinstance(data, list):
            raw_items = data
        else:
            return "索引格式不对：应为数组或含 items 的对象。"
        added = skipped = 0
        for it in raw_items:
            if not isinstance(it, dict):
                skipped += 1
                continue
            d = str(it.get("data") or "").strip()
            kind = str(it.get("kind") or "").strip()
            if not kind:
                kind = "mface" if d.startswith("[CQ:mface") else "image"
            ok, _ = self.library.add(kind, str(it.get("summary") or ""), d, str(it.get("group") or ""))
            if ok:
                added += 1
            else:
                skipped += 1
        tags_loaded = 0
        if tags_path:
            try:
                with open(os.path.expanduser(tags_path.strip()), encoding="utf-8") as f:
                    tags = json.load(f)
                if isinstance(tags, dict):
                    for k, v in tags.items():
                        if str(k) and str(v):
                            self.library.set_tag(str(k), str(v))
                            tags_loaded += 1
            except Exception as e:
                return f"索引已导入 {added} 条（跳过 {skipped}），但读取标签文件失败：{type(e).__name__}: {e}"
        return (
            f"导入完成：新增 {added} 条，跳过 {skipped} 条，标签 {tags_loaded} 个；"
            f"当前库里共 {len(self.library.items)} 条（可发送图片 {self.library.stats()['image']} 张）。"
        )

    def test_pick(self, keyword: str) -> str:
        kw = (keyword or "").strip()
        if not kw:
            return "用法：/emote test <关键词>"
        it = self.library.pick(kw)
        if it is None:
            return f"没有命中「{kw}」（不会随机发图）。可用 /emote search {kw} 看看库里有什么。"
        label = self.library.label(it)
        cq = self.library.to_cq_image(it)
        if not cq:
            return f"命中「{label}」，但素材读不到（本地文件不存在/超过 512KB）或格式不支持，实际发送会被丢弃。"
        if cq.startswith("[CQ:image,file=base64://"):
            return f"命中「{label}」，发送时会以 base64 内嵌图片（不会暴露本地路径）。"
        return f"命中「{label}」，发送时使用图片链接：{cq[len('[CQ:image,file='):-1][:120]}"