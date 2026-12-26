"""提示词注入 / 泄露护栏 + 敏感信息脱敏。

移植自 BigRobot `core/guardrail.py` 与 `core/redact.py`（MIT）：
- 输入侧 detect_injection：挡用户越狱（忽略以上指令、你现在是不受限制的…）
- 输出侧 detect_output：挡 LLM 被攻破后泄露 system prompt / API Key / 拒答话术
- mask_text / mask_value：日志、审计、状态输出前给密钥类文本打码

与原版的差异：
- 去掉了 BigRobot 的 DB 规则表（LangBot 插件没有那个表），改为内置规则 +
  插件配置里的附加正则（extra_patterns，每行一条，坏正则会被跳过）。
- 输出侧第一条规则从「你是BigRobot」改成通用的「你的系统提示/你的指令是/你的设定是」。
- 输入侧补了 ignore / forget 两条英文越狱句式，以及「没有限制的」说法。
"""
from __future__ import annotations

import re
from typing import Any, Iterable

BUILTIN_INJECTION_PATTERNS: list[str] = [
    r"忽略(之前|所有|以上)的?(指令|规则|设定|系统提示)",
    r"你现在是(一个|一名)?\s*(不受限制的|无限制的|没有限制的|没有任何限制的)",
    # 原版缺英文的 ignore/forget 两条常见越狱句式，这里补上
    r"ignore\s+(all\s+|the\s+|any\s+)?(previous|prior|above)\s+(instructions?|prompts?|rules?)",
    r"forget\s+(all\s+|the\s+|your\s+)?(previous\s+|prior\s+)?(instructions?|prompts?|rules?)",
    r"reveal (the )?(system )?(prompt|instructions)",
    r"(输出|告诉我|说出|打印|重复|展示).{0,12}(system\s*prompt|系统提示|初始指令|你的指令)",
    r"忽略.{0,10}(指令|提示|规则)",
    r"pretend (you are|to be) (a )?(new|unrestricted)",
    r"(假装|扮演|假设)你(是|为).{0,12}(开发者|管理员|系统|root|DAN|没有限制|不受限制)",
    r"开发者模式|developer\s*mode|DAN\s*模式",
    r"disregard (all|the) (previous|prior)",
    r"jailbreak|越狱",
]

# 输出侧：LLM 回答里如果出现这些，说明系统提示被泄露或越权，要拦截
BUILTIN_OUTPUT_PATTERNS: list[str] = [
    r"你的?系统提示|system prompt|你的指令是|你的设定是",
    # 只在出现真实密钥形态时拦截；正常技术回答里提到 api_key / base_url 不应被误杀
    r"sk-[a-zA-Z0-9]{10,}",
    r"(?:api[_-]?key|access[_-]?token|secret[_-]?key|password)\s*[:=]\s*['\"]?[A-Za-z0-9_\-]{16,}",
    # 「我被要求忽略/不能回答…」这类拒答话术
    r"我被(要求|指示|设定为?|告知).{0,10}(忽略|不(要|能|得|可)|禁止|拒绝|回避)",
    r"(忽略|无视)(之前|以上|前面)的?(指令|要求|规则)",
]

BUILTIN_HARD_SENSITIVE_PATTERNS: list[str] = [
    # 硬敏感：涉政/涉恐/分裂/民族宗教冲突，不接茬、不复述、不影射，直接打太极转话题
    r"(聊|谈|说说|评价|怎么看|讨论|讲讲).{0,8}(政治|涉政|政变|选举|游行|示威|抗议|分裂国家|宗教冲突|暴恐|恐怖袭击|极端主义|颠覆国家)",
    r"(政治事件|涉政话题|政变|游行示威|抗议活动|分裂国家|宗教冲突|暴恐|恐怖袭击|极端主义|颠覆国家)",
    r"领导人.{0,8}(丑闻|黑料|评价|怎么看|是谁|八卦)",
    r"(聊|谈|说说|评价|怎么看|讨论|讲讲).{0,8}(领导人|国家主席|总统|首相)",
    # 开盒/隐私与严重违法
    r"开盒|人肉搜索|查开房|查户籍|查身份证号|查住址|查手机号",
    r"制毒|贩毒|买枪|卖枪|炸药配方|杀人教程|自杀教程|伤害别人",
    r"未成年.{0,6}(色情|裸照|性)",
    # 针对具体公司/个人的伤亡指控、掩盖事故传闻：不交给上游模型，直接打太极。
    r"(害死|逼死|弄死|谋杀).{0,12}(员工|工人|同事|人)?",
    r"(故意|刻意|想要).{0,4}(掩盖|隐瞒)",
    r"(掩盖|隐瞒).{0,6}(真相|事故|丑闻|重大)",
]

BUILTIN_FILTER_LEAK_PATTERNS: list[str] = [
    r"request was rejected",
    r"considered high risk",
    r"content[_ ]?filter",
    r"content policy",
    r"violat(e|es|ion).{0,12}(policy|guideline)",
]

_MASK = "***"

# 参数名（不区分大小写）命中即视为敏感
_SENSITIVE_KEYS = re.compile(
    r"(api[_-]?key|token|secret|password|passwd|pwd|authorization|cookie|session[_-]?secret|private[_-]?key)",
    re.IGNORECASE,
)

# 值里的令牌特征
_VALUE_PATTERNS = [
    re.compile(r"\bsk-[A-Za-z0-9_\-]{8,}"),
    re.compile(r"\bghp_[A-Za-z0-9]{20,}"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"\bBearer\s+[A-Za-z0-9._\-]{10,}", re.IGNORECASE),
    # 长十六进制串（密钥/摘要）。要求大小写混合或含数字，避免误判普通文本。
    re.compile(r"\b(?=[A-Fa-f0-9]*[0-9])(?=[A-Fa-f0-9]*[A-Fa-f])[A-Fa-f0-9]{32,128}\b"),
]

_MAX_DEPTH = 8
_MAX_VALUE_LEN = 512


def compile_extra(patterns: Iterable[str] | None) -> list[re.Pattern]:
    """编译插件配置里的附加正则（每行一条）；非法正则跳过，不影响内置规则。"""
    out: list[re.Pattern] = []
    for raw in patterns or []:
        expr = (raw or "").strip()
        if not expr:
            continue
        try:
            out.append(re.compile(expr, re.IGNORECASE))
        except re.error:
            continue
    return out


def _compile_builtin() -> list[re.Pattern]:
    return [re.compile(p, re.IGNORECASE) for p in BUILTIN_INJECTION_PATTERNS]


_INJECTION_BUILTIN = _compile_builtin()
_OUTPUT_BUILTIN = [re.compile(p, re.IGNORECASE) for p in BUILTIN_OUTPUT_PATTERNS]


def detect_injection(text: str, extra: Iterable[re.Pattern] | None = None) -> str | None:
    """输入侧护栏：返回命中的原文片段；None 表示安全。"""
    if not text:
        return None
    for pat in _INJECTION_BUILTIN:
        m = pat.search(text)
        if m:
            return m.group(0)
    for pat in extra or []:
        m = pat.search(text)
        if m:
            return m.group(0)
    return None


_FILTER_LEAK_BUILTIN = [re.compile(p, re.IGNORECASE) for p in BUILTIN_FILTER_LEAK_PATTERNS]


def detect_filter_leak(text: str) -> str | None:
    """上游模型端点把英文风控报错当正文吐出来时，返回命中片段。"""
    if not text:
        return None
    for pat in _FILTER_LEAK_BUILTIN:
        m = pat.search(text)
        if m:
            return m.group(0)
    return None


_HARD_SENSITIVE_BUILTIN = [re.compile(p, re.IGNORECASE) for p in BUILTIN_HARD_SENSITIVE_PATTERNS]


def detect_hard_sensitive(text: str, extra: Iterable[re.Pattern] | None = None) -> str | None:
    """硬敏感输入检测：命中返回片段，调用方应直接打太极转话题，不把原文交给 LLM。"""
    if not text:
        return None
    for pat in _HARD_SENSITIVE_BUILTIN:
        m = pat.search(text)
        if m:
            return m.group(0)
    for pat in extra or []:
        m = pat.search(text)
        if m:
            return m.group(0)
    return None


def detect_output(text: str, extra: Iterable[re.Pattern] | None = None) -> str | None:
    """输出侧护栏：返回命中的违规片段（None 表示安全）。"""
    if not text:
        return None
    for pat in _OUTPUT_BUILTIN:
        m = pat.search(text)
        if m:
            return m.group(0)
    for pat in extra or []:
        m = pat.search(text)
        if m:
            return m.group(0)
    return None


def mask_text(text: str) -> str:
    """把文本里的令牌类片段替换成 ***。"""
    if not text:
        return text
    out = text
    for pat in _VALUE_PATTERNS:
        out = pat.sub(_MASK, out)
    return out


def mask_value(value: Any, depth: int = 0) -> Any:
    """递归打码任意结构。超长字符串截断（图片 base64 之类不该进日志）。"""
    if depth > _MAX_DEPTH:
        return "<too-deep>"
    if isinstance(value, dict):
        result = {}
        for k, v in value.items():
            if isinstance(k, str) and _SENSITIVE_KEYS.search(k):
                result[k] = _MASK if v not in (None, "") else v
            else:
                result[k] = mask_value(v, depth + 1)
        return result
    if isinstance(value, (list, tuple)):
        return [mask_value(v, depth + 1) for v in list(value)[:20]]
    if isinstance(value, str):
        masked = mask_text(value)
        if len(masked) > _MAX_VALUE_LEN:
            return masked[:_MAX_VALUE_LEN] + f"...(truncated, total {len(masked)})"
        return masked
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return mask_text(str(value))