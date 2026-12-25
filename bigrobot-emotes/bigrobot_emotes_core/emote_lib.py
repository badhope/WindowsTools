"""群友梗图收藏库（移植自 BigRobot `gateway/humanize.py::EmoteLib` + `core/tools.py::tool_search_emote`，MIT）。

LangBot 版差异：
- 存储从 index.json + tags.json 换成插件 KV 里的一份可 JSON 序列化状态（items + tags）；
- LangBot 无法回放 OneBot 的 `[CQ:mface,...]` 商城表情，也无法访问任意本地路径，
  所以**只发送 kind=image 且 data 为 http(s) 链接 / base64:// / 可读本地文件**的条目；
  mface 条目仍保留在库里（便于从 BigRobot 旧库导入与检索提示），但不会被选中发送；
- 本地文件在发送时读成 base64（≤512KB），避免 LangBot 与 NapCat 分容器时读不到路径。
"""
from __future__ import annotations

import base64
import os
import random
import re
import time
from typing import Callable, Iterable

EMOTE_MARK_RE = re.compile(r"[\[（(【]\s*表情包\s*[:：]\s*([^\]）)】]{1,16}?)\s*[\]）)】]")
MAX_LOCAL_BYTES = 512 * 1024
MAX_DATA_LEN = 2000

# 情绪词 → 视觉标签同义词：模型写「开心」而库里标的是「得意」时也要能命中
EMOTE_SYNONYMS: dict[str, list[str]] = {
    "开心": ["开心", "得意", "微笑", "大笑", "爆笑", "比耶"],
    "高兴": ["开心", "得意", "微笑", "大笑"],
    "笑": ["爆笑", "大笑", "微笑", "捂嘴笑", "搞笑", "坏笑"],
    "笑哭": ["爆笑", "大笑", "捂嘴笑", "搞笑"],
    "无语": ["无语", "无奈", "蛤", "呆"],
    "尴尬": ["尴尬", "无语", "流汗", "汗"],
    "委屈": ["委屈", "快哭了", "可怜", "冒个泡"],
    "难过": ["哭泣", "大哭", "委屈", "流泪"],
    "生气": ["发怒", "生气", "炸毛", "怒"],
    "惊讶": ["惊讶", "震惊", "张嘴", "问号", "疑惑"],
    "疑惑": ["疑惑", "问号", "思考", "怀疑"],
    "思考": ["思考", "疑惑", "怀疑", "托腮"],
    "害羞": ["害羞", "脸红", "可爱"],
    "可爱": ["可爱", "猫", "猫娘", "撒娇"],
    "得意": ["得意", "傲娇", "叉腰", "比耶"],
    "嘲讽": ["嘲讽", "得意", "坏笑", "鄙视"],
    "困": ["睡觉", "困", "打哈欠", "趴着"],
    "累": ["打哈欠", "趴着", "思考", "无语"],
    "晚安": ["打哈欠", "睡觉", "趴着", "微笑"],
    "早安": ["早上好", "比耶", "微笑"],
    "加油": ["比耶", "奋斗", "鼓励"],
    "吃瓜": ["吃瓜", "冒泡", "看戏"],
    "摸鱼": ["躺", "打哈欠", "冒泡"],
    "猫": ["猫", "猫娘"],
    "猫咪": ["猫", "猫娘"],
    "猫猫": ["猫", "猫娘"],
    "小猫": ["猫", "猫娘"],
    "狗": ["狗"],
    "狗狗": ["狗"],
    "熊猫": ["熊猫头"],
    "搞笑": ["爆笑", "搞笑", "大笑", "抽象", "捧腹大笑"],
    "抽象": ["抽象", "搞笑", "熊猫头", "文字图", "奶蛙"],
    "捧腹大笑": ["捧腹大笑", "爆笑", "大笑", "笑到捂肚子"],
    "狂笑": ["狂笑", "仰天狂笑", "爆笑", "大笑", "捧腹大笑"],
    "大笑": ["大笑", "捧腹大笑", "爆笑", "仰头大笑"],
    "爆笑": ["爆笑", "捧腹大笑", "大笑", "笑喷"],
    "笑死": ["笑死", "爆笑", "大笑", "捧腹大笑", "笑到捂肚子"],
    "绷不住": ["绷不住", "爆笑", "大笑", "捧腹大笑"],
    "难绷": ["难绷", "绷不住", "爆笑", "捧腹大笑"],
    "笑出声": ["笑出声", "大笑", "爆笑", "捧腹大笑"],
    "笑喷": ["笑喷", "爆笑", "大笑", "捧腹大笑"],
    "奶蛙": ["奶蛙", "捧腹大笑", "大笑"],
    "幸灾乐祸": ["幸灾乐祸", "指着你大笑", "嘲笑", "缺德笑", "看乐子"],
    "嘲笑": ["嘲笑", "嘲讽", "指着你大笑", "幸灾乐祸", "就这"],
    "嘲讽": ["嘲讽", "嘲笑", "就这", "指着你大笑", "斜眼"],
    "憋笑": ["憋笑", "偷笑", "大笑"],
    "看戏": ["看戏", "吃瓜", "刷手机"],
    "看乐子": ["看乐子", "幸灾乐祸", "你已急哭", "吃瓜", "嘲讽"],
    "你急了": ["你已急哭", "急哭", "幸灾乐祸", "破防", "嘲讽"],
    "急哭": ["你已急哭", "你急了", "幸灾乐祸", "破防"],
    "笑麻": ["捧腹大笑", "对称笑到变形", "爆笑", "狂笑", "笑死"],
    "笑到变形": ["对称笑到变形", "对称", "抽象", "狂笑", "爆笑"],
    "看到离谱": ["看小熊笑出声", "捧腹大笑", "狂笑", "笑出声"],
    "看小熊": ["看小熊笑出声", "捧腹大笑", "憋不住"],
    "川大": ["川大捧腹大笑", "川大", "大学", "高校", "名校"],
    "大学": ["川大捧腹大笑", "川大", "校园", "高校"],
    "贴吧": ["贴吧", "滑稽", "流汗黄豆", "熊猫头", "狗头"],
    "滑稽": ["滑稽", "斜眼笑", "坏笑", "贴吧"],
    "斜眼笑": ["斜眼笑", "滑稽", "坏笑", "狗头"],
    "阴阳怪气": ["阴阳怪气", "滑稽", "斜眼笑", "流汗黄豆"],
    "阴阳": ["阴阳怪气", "滑稽", "斜眼笑"],
    "狗头": ["狗头", "狗头保命", "保命"],
    "狗头保命": ["狗头保命", "狗头", "保命", "反讽"],
    "保命": ["保命", "狗头保命", "狗头"],
    "黄豆": ["流汗黄豆", "黄豆", "流汗"],
    "流汗": ["流汗黄豆", "汗", "无语", "尴尬"],
    "熊猫头": ["熊猫头", "问号", "无语", "疑惑"],
    "问号": ["问号", "疑惑", "一脸懵", "什么意思", "怎么了"],
    "麻了": ["麻了", "流汗黄豆", "世界有病", "无语"],
    "蚌埠住": ["蚌埠住", "流汗黄豆", "绷不住", "无语"],
    "破防": ["破防", "捂脸", "悲伤", "苦笑"],
    "社死": ["社死", "捂脸", "头凉", "尴尬"],
    "可爱捏": ["可爱", "猫", "撒娇"],
}
RANDOM_WORDS = ("随便", "任意", "随机")


def expand_keywords(keyword: str) -> list[str]:
    """关键词 → 同义词集合（保持原词优先）。"""
    kw = (keyword or "").strip()
    if not kw:
        return []
    out = [kw]
    for syn in EMOTE_SYNONYMS.get(kw, []):
        if syn not in out:
            out.append(syn)
    return out


def keyword_tokens(keyword: str) -> list[str]:
    kws: list[str] = []
    for part in re.split(r"[，,、\s]+", (keyword or "").strip()):
        for k in expand_keywords(part):
            if k and k not in kws:
                kws.append(k)
    return kws


class EmoteLib:
    def __init__(
        self,
        items: Iterable[dict] | None = None,
        tags: dict | None = None,
        *,
        max_items: int = 120,
        base_dir: str = "",
        rng: Callable[[], float] = random.random,
    ):
        self.max_items = max(1, int(max_items))
        self.base_dir = base_dir or ""
        self.rng = rng
        self.items: list[dict] = []
        for it in items or []:
            if not isinstance(it, dict):
                continue
            kind = str(it.get("kind") or "image")
            data = str(it.get("data") or "").strip()
            if kind not in ("mface", "image") or not data:
                continue
            self.items.append({
                "kind": kind,
                "summary": str(it.get("summary") or "").strip()[:80],
                "data": data,
                "group": str(it.get("group") or "")[:60],
                "ts": float(it.get("ts") or 0),
            })
        self.tags: dict[str, str] = {
            str(k): str(v) for k, v in (tags or {}).items() if str(k) and str(v)
        } if isinstance(tags, dict) else {}
        self._recent: list[str] = []

    # ---------------- basic ----------------

    def __len__(self) -> int:
        return len(self.items)

    def label(self, item: dict) -> str:
        data = str(item.get("data") or "")
        return str(self.tags.get(data) or item.get("summary") or item.get("name") or "未命名")

    def set_tag(self, data: str, tag: str) -> None:
        data, tag = str(data or ""), str(tag or "").strip()
        if data and tag:
            self.tags[data] = tag[:40]

    def export(self) -> dict:
        return {"version": 1, "items": self.items[-self.max_items:], "tags": self.tags}

    def load(self, state: dict | None) -> None:
        if not isinstance(state, dict):
            return
        fresh = EmoteLib(
            state.get("items") if isinstance(state.get("items"), list) else [],
            state.get("tags") if isinstance(state.get("tags"), dict) else {},
            max_items=self.max_items,
            base_dir=self.base_dir,
            rng=self.rng,
        )
        self.items = fresh.items
        self.tags = fresh.tags

    # ---------------- mutate ----------------

    def add(self, kind: str, summary: str, data: str, group: str = "") -> tuple[bool, str]:
        kind = str(kind or "image").strip()
        summary = (summary or "").strip()[:80]
        data = (data or "").strip()
        if kind not in ("mface", "image"):
            return False, "kind 只能是 image（图片链接/文件）或 mface（商城表情，仅存档不可发送）"
        if not data or len(data) > MAX_DATA_LEN:
            return False, "data 为空或过长"
        key = (kind, data)
        if any((it["kind"], it["data"]) == key for it in self.items[-50:]):
            return False, "已在收藏库里（最近 50 条内去重）"
        self.items.append({"kind": kind, "summary": summary, "data": data, "group": group, "ts": time.time()})
        if len(self.items) > self.max_items:
            self.items = self.items[-self.max_items:]
        return True, ""

    def remove_at(self, index_1based: int) -> dict | None:
        idx = int(index_1based) - 1
        if 0 <= idx < len(self.items):
            return self.items.pop(idx)
        return None

    # ---------------- sendability ----------------

    def local_path(self, data: str) -> str:
        raw = str(data or "")
        if raw.startswith("file://"):
            raw = raw[7:]
        if raw and not os.path.isabs(raw) and self.base_dir:
            raw = os.path.join(self.base_dir, raw)
        return raw

    def to_cq_image(self, item: dict) -> str:
        """把库条目翻成 `[CQ:image,file=...]` 记号；不可发送返回空串。"""
        if item.get("kind") != "image":
            return ""
        data = str(item.get("data") or "").strip()
        if data.lower().startswith(("http://", "https://")):
            return f"[CQ:image,file={data}]"
        if data.startswith("base64://"):
            return f"[CQ:image,file={data}]"
        path = self.local_path(data)
        try:
            with open(path, "rb") as f:
                raw = f.read(MAX_LOCAL_BYTES + 1)
        except OSError:
            return ""
        if not raw or len(raw) > MAX_LOCAL_BYTES:
            return ""
        return "[CQ:image,file=base64://" + base64.b64encode(raw).decode("ascii") + "]"

    # ---------------- pick ----------------

    def pick(self, keyword: str = "", kinds: tuple[str, ...] = ("image",)) -> dict | None:
        """按关键词挑一张可发送的图；无命中返回 None（不回退随机甩图）。"""
        pool_all = [it for it in self.items if it["kind"] in kinds]
        if not pool_all:
            return None
        kw = (keyword or "").strip()
        if kw and kw not in RANDOM_WORDS:
            kws = keyword_tokens(kw)

            def _hit_score(it: dict) -> int:
                summary = str(it.get("summary") or "")
                tag_text = str(self.tags.get(str(it.get("data") or "")) or "")
                toks = [t for t in re.split(r"[，,、\s]+", tag_text) if t]
                score = 0
                for i, k in enumerate(kws):
                    weight = max(1, len(kws) - i)
                    if k in toks or k == summary.strip():
                        score = max(score, 2 * weight)
                    elif k in tag_text or k in summary:
                        score = max(score, weight)
                return score

            scored = [(_hit_score(it), it) for it in pool_all]
            best = max((s for s, _ in scored), default=0)
            if best <= 0:
                return None
            pool = [it for s, it in scored if s == best]
        else:
            pool = pool_all[-60:]
        if len(pool) > 1:
            fresh = [it for it in pool if str(it.get("data") or "") not in self._recent[-8:]]
            if fresh:
                pool = fresh
        chosen = pool[min(len(pool) - 1, int(self.rng() * len(pool)))]
        self._recent.append(str(chosen.get("data") or ""))
        self._recent = self._recent[-8:]
        return chosen

    def pick_cq(self, keyword: str) -> str:
        for _ in range(2):
            it = self.pick(keyword)
            if it is None:
                return ""
            cq = self.to_cq_image(it)
            if cq:
                return cq
        return ""

    def render(self, text: str) -> str:
        """[表情包:关键词] → `[CQ:image,file=...]`；库空/无命中则删除标记。"""
        return EMOTE_MARK_RE.sub(lambda m: self.pick_cq(m.group(1)), text or "")

    # ---------------- search (tool + command) ----------------

    def search(self, keyword: str = "", kinds: tuple[str, ...] = ("image",), limit: int = 10) -> dict:
        """检索收藏库。返回 hits / matched / unsendable 等，语义对齐 BigRobot tool_search_emote。"""
        sendable = [it for it in self.items if it["kind"] in kinds]
        unsendable = [it for it in self.items if it["kind"] not in kinds]
        kw = (keyword or "").strip()
        if not self.items:
            return {"count": 0, "matched": False, "labels": [], "hits": [], "unsendable": 0,
                    "empty": True, "total": 0}

        def label(it: dict) -> str:
            return self.label(it)

        if not kw:
            hits = sendable[-min(10, len(sendable)):] if sendable else []
            return {
                "count": len(hits), "matched": False, "labels": [label(i) for i in hits],
                "hits": hits, "unsendable": len(unsendable), "empty": not sendable,
                "total": len(sendable),
            }

        orig = [t for t in re.split(r"[，,、\s]+", kw) if t]
        kws = keyword_tokens(kw)
        syns = [k for k in kws if k not in orig]
        hits = [i for i in sendable if any(k in label(i) or k in str(i.get("summary") or "") for k in kws)]
        if not hits:
            return {
                "count": 0, "matched": False, "labels": [label(i) for i in sendable[:20]],
                "hits": [], "unsendable": len(unsendable), "empty": not sendable,
                "total": len(sendable),
            }

        def _score(it: dict) -> tuple[int, int, int, int, int]:
            """字典序：原词命中数 > 原词总命中 > 整词精确 > 同义词命中 > 短语。找「猫」不该先挑出「猫娘撒娇」。"""
            lab = label(it)
            summ = str(it.get("summary") or "")
            orig_in_lab = sum(1 for o in orig if o in lab)
            orig_total = orig_in_lab + sum(1 for o in orig if o in summ)
            syn_in_lab = sum(1 for k in syns if k in lab)
            phrase = 1 if kw in lab else 0
            exact = 1 if any(o == lab.strip() for o in orig) else 0
            return (orig_in_lab, orig_total, exact, syn_in_lab, phrase)

        hits.sort(key=_score, reverse=True)
        shown = hits[:limit]
        matched = any(any(k in label(i) for k in orig) for i in shown)
        return {
            "count": len(hits), "matched": matched, "labels": [label(i) for i in shown],
            "hits": shown, "unsendable": len(unsendable), "empty": False, "total": len(sendable),
        }

    def stats(self) -> dict:
        images = sum(1 for i in self.items if i["kind"] == "image")
        return {
            "total": len(self.items),
            "image": images,
            "mface": len(self.items) - images,
            "tags": len(self.tags),
            "max_items": self.max_items,
        }