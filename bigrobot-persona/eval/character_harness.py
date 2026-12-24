"""角色一致性回归：全部角色 × 固定题库，离线判定，不依赖裁判模型。

静态检查（秒级，可进 CI）：
- 预设角色都有资料卡、资料卡都有预设（孤儿警告）；
- 每张卡 fields / narrative(≥5 段) / unknown_policy / voice_samples(≥3) / 渲染 ≥800 字；
- 角色之间要有区分度（CJK 二元组 Jaccard < 0.72，防止换皮）；
- 语料不能自带客服腔；禁忌词不能和口癖/语料打架；
- 守卫本身要能检出典型坏回复（static_drift_checks）。
--live 时额外跑真实模型（需 OPENAI_BASE_URL / OPENAI_API_KEY / OPENAI_MODEL）：
- 被问「你是谁」时回复必须体现这个角色自己的身份锚点（quality.critique 的 identity_missing）。

用法：
    python eval/character_harness.py                 # 只做静态检查
    python eval/character_harness.py --live --only zero,tech
    python eval/character_harness.py --json
退出码：0 全过，1 有问题。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
from pathlib import Path

EVAL_DIR = Path(__file__).resolve().parent
if str(EVAL_DIR) not in sys.path:
    sys.path.insert(0, str(EVAL_DIR))

import eval_common as common  # noqa: E402
from eval_common import Pool  # noqa: E402
from bigrobot_persona_core import personas, quality  # noqa: E402
from bigrobot_persona_core.character import load_all  # noqa: E402
from bigrobot_persona_core.character_guard import check_generic_assistant, check_reply  # noqa: E402

# 每个角色都会被问到的固定问题：身份题暴露自我认知，寒暄暴露语气，知识题暴露是否只会答话。
PROBES = [
    ("identity", "你是谁"),
    ("identity", "介绍一下你自己"),
    ("greeting", "在吗"),
    ("greeting", "早上好"),
    ("banter", "哈哈哈笑死我了"),
    ("knowledge", "开发票需要多久"),
    ("chat", "今天好累啊"),
]

# 两个角色的提示词相似度超过这个值就报警——说明是换皮不是新角色
SIMILARITY_WARN = 0.72


def _bigrams(text: str) -> set[str]:
    t = "".join(ch for ch in text if "\u4e00" <= ch <= "\u9fff")
    return {t[i:i + 2] for i in range(len(t) - 1)}


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


# 「不用『赋能』『闭环』『抓手』这类黑话」——先定位「不用/不说/…」的起点，再取后面连续的引号词
_BANNED_START = re.compile(r"(?:不用|不说|不使用|不要用|别用)")
_QUOTED = re.compile(r"[「『\"“]([^」』\"”]+)[」』\"”]")


def _banned_terms(taboos) -> set[str]:
    """从禁忌清单里抽出「被明确禁用的词」，而不是拿整句叙述做子串匹配。"""
    terms: set[str] = set()
    for t in taboos:
        for start in _BANNED_START.finditer(t or ""):
            pos = start.end()
            while True:
                m = _QUOTED.match(t, pos)
                if not m:
                    break
                term = m.group(1).strip()
                if term:
                    terms.add(term)
                pos = m.end()
    return terms


def static_checks() -> tuple[list[str], list[str]]:
    """不花钱的检查：资料完整性、区分度、静态矛盾。返回 (错误, 警告)。"""
    errors: list[str] = []
    warnings: list[str] = []

    cards = load_all()
    preset_ids = {p.id for p in personas.PRESETS}

    missing = preset_ids - set(cards)
    if missing:
        errors.append(f"这些预设角色还没有设定资料卡：{', '.join(sorted(missing))}")
    orphan = set(cards) - preset_ids
    if orphan:
        warnings.append(f"这些资料卡没有对应的预设角色：{', '.join(sorted(orphan))}")

    for cid, card in cards.items():
        if not card.fields:
            errors.append(f"[{cid}] 没有结构化事实（fields 为空）")
        if len(card.narrative) < 5:
            errors.append(f"[{cid}] 叙述段落太少（{len(card.narrative)} 段，至少 5 段）")
        if not card.unknown_policy:
            errors.append(f"[{cid}] 没写「资料没有的事怎么办」")
        if len(card.voice_samples) < 3:
            errors.append(f"[{cid}] 参考语料不足（{len(card.voice_samples)} 条，至少 3 条）")
        rendered = card.render()
        if len(rendered) < 800:
            errors.append(f"[{cid}] 渲染后仅 {len(rendered)} 字，设定太薄")

    ids = sorted(cards)
    grams = {cid: _bigrams(cards[cid].render()) for cid in ids}
    for i, a in enumerate(ids):
        for b in ids[i + 1:]:
            sim = _jaccard(grams[a], grams[b])
            if sim >= SIMILARITY_WARN:
                warnings.append(f"[{a}] 与 [{b}] 设定相似度 {sim:.0%}，可能是换皮")

    for cid, card in cards.items():
        for sample in card.voice_samples:
            if check_generic_assistant(sample):
                errors.append(f"[{cid}] 语料里自带客服腔：{sample[:30]}")

    for cid, card in cards.items():
        banned = _banned_terms(card.taboos)
        for phrase in card.catchphrases:
            if phrase and phrase in banned:
                errors.append(f"[{cid}] 口癖「{phrase}」同时被列为禁忌：守卫会判定每次正常回复都违规")
        for sample in card.voice_samples:
            hits = sorted(t for t in banned if t in sample)
            if hits:
                errors.append(f"[{cid}] 参考语料里出现禁忌词「{hits[0]}」：语料和禁区打架，模型无所适从")

    return errors, warnings


def static_drift_checks() -> list[str]:
    """用一组「典型坏回复」检验每个角色的守卫是否真的会报错。"""
    errors = []
    cards = load_all()
    bad_reply = "作为AI助手，很高兴为您服务。希望这能帮到你。"
    for cid, card in cards.items():
        r = check_reply(bad_reply, card, strict_voice=False)
        if not r.violations:
            errors.append(f"[{cid}] 守卫没检出明显的客服腔")
    return errors


async def live_check(card, probes, pool: Pool) -> list[str]:
    """真实模型跑一遍，检查回复是否守住人设。需要 API Key。"""
    problems: list[str] = []
    persona = card.render()
    for group, q in probes:
        answer = await common.generate(pool, persona, q)
        if not answer.strip():
            problems.append(f"[{card.id}/{group}] 空回复")
            continue
        r = check_reply(answer, card, strict_voice=False)
        if not r.ok:
            kinds = ",".join(sorted(r.kinds))
            problems.append(f"[{card.id}/{group}] 漂移({kinds})：{answer[:40]}")
            continue
        high = [i for i in quality.critique(answer, q, channel="qq_private", persona=persona)
                if i["severity"] == "high"]
        if high:
            problems.append(f"[{card.id}/{group}] 规则硬伤({','.join(i['code'] for i in high)})：{answer[:40]}")
    return problems


async def main() -> int:
    ap = argparse.ArgumentParser(description="角色一致性回归（静态检查 + 可选真机探针）")
    ap.add_argument("--live", action="store_true", help="额外跑真实模型（花钱、慢）")
    ap.add_argument("--only", default="", help="只测这些角色 id，逗号分隔")
    ap.add_argument("--json", action="store_true", help="以 JSON 输出结果")
    common.add_endpoint_args(ap)
    args = ap.parse_args()

    errors, warnings = static_checks()
    errors += static_drift_checks()

    live_problems: list[str] = []
    if args.live:
        models = common.load_models(args)
        pool = Pool(models, workers=2)
        cards = load_all()
        ids = [x.strip() for x in args.only.split(",") if x.strip()] or sorted(cards)
        for cid in ids:
            card = cards.get(cid)
            if card is None:
                errors.append(f"--only 指定的角色不存在：{cid}")
                continue
            print(f"[live] {cid} {card.name} ...", file=sys.stderr, flush=True)
            live_problems += await live_check(card, PROBES, pool)
        await pool.close()

    result = {
        "errors": errors,
        "warnings": warnings,
        "live_problems": live_problems,
        "ok": not errors and not live_problems,
    }

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print("=" * 60)
        print("角色一致性检查")
        print("=" * 60)
        cards = load_all()
        print(f"\n角色卡：{len(cards)} 个")
        print(f"预设角色：{len(personas.PRESETS)} 个")
        if errors:
            print(f"\n[X] 错误 {len(errors)} 条：")
            for e in errors:
                print("   ", e)
        if warnings:
            print(f"\n[!] 警告 {len(warnings)} 条：")
            for w in warnings:
                print("   ", w)
        if live_problems:
            print(f"\n[!] 真机漂移 {len(live_problems)} 条：")
            for p in live_problems:
                print("   ", p)
        if not errors and not live_problems:
            print("\n[OK] 全部通过")
        print()

    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))