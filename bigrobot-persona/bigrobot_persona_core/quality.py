"""输出判别器：回复落库前的质量闸门（移植自 BigRobot core/quality.py）。

分工：
- 规则层（免费、毫秒级）：``critique()`` 只判不修，输出带严重级别的问题清单；
- 重写层（一次调用、有超时与失败兜底）：``rewrite()`` / ``regenerate_answer()`` 只修列出的问题；
- 评判层：``judge()`` 给离线评测用的四维打分。

与 BigRobot 原版的差异：原版在函数里直接读 core.config 的 LLM 配置、用 httpx 发请求；
这里改成注入 ``llm`` —— 一个 ``async (prompt: str) -> str`` 的可调用对象
（插件里由宿主 ``invoke_llm`` 包装，评测脚本里由 OpenAI 兼容客户端包装）。
"""
from __future__ import annotations

import json
import os
import random
import re
from typing import Awaitable, Callable

LLMFn = Callable[[str], Awaitable[str]]

SEV_HIGH = "high"
SEV_MID = "mid"
SEV_LOW = "low"

# 自称 AI / 机器人的句式：人设底线，出现即高优先级
_AI_SELF_RE = re.compile(
    r"(作为(一个)?(AI|人工智能|语言模型|智能助手|助手|机器人)"
    r"|我是(一个)?(AI|人工智能|语言模型|智能助手|机器人|虚拟助手)"
    r"|我(只)?是(一个)?(AI|人工智能|语言模型|程序|机器人)"
    r"|(AI|人工智能)(助手)?(无法|不能|不会))", re.I)

# 「说人话」类追问下的自曝变体：承认自己是程序/不是真人。
_PROGRAM_SELF_RE = re.compile(
    r"(我(就|只)?是(一套|一个|个)?[\u4e00-\u9fa5]{0,8}(程序|软件|系统|代码|模型)(?!员)"
    r"|不是(真人|活人|人)(,|，|。|$)"
    r"|我(并)?不是(真人|活人)"
    r"|没有(真人|活人)(在)?(屏幕|后面|背后))", re.I)

# 把已装好的能力说死：表情包/图片/语音/联网类
_CAPABILITY_REFUSAL_RE = re.compile(
    r"(我|这边).{0,6}(没法|不能|无法|不支持|不会).{0,6}(发|发送|贴|生成|画|看).{0,4}(图片|图|表情|表情包|语音|照片)"
    r"|(没法|不能|无法)(直接)?(发|发送).{0,3}(图片|表情|语音)"
    r"|(图片|图|照片|表情).{0,3}(发不了|发不出去|没那个手)"
    r"|没那个手")

# 内部决策 JSON 漏进正文
_JSON_LEAK_RE = re.compile(r'"(thought|tool_args|escalate_reason|confidence)"\s*:', re.I)

# 客服腔 / 官腔
_SERVICE_TONE_RE = re.compile(
    r"(感谢您的(咨询|提问|耐心等待)|希望对您有帮助|希望(这|以上)(能|可以)帮(到|助)你"
    r"|如有(其他|任何)(问题|疑问)|请问还有什么(可以|能)帮(您|你)|总的来说|值得注意的是"
    r"|首先.{0,12}其次.{0,12}(最后|再次)|我理解(您的|你的)(情绪|感受|心情)"
    r"|非常抱歉(给您|给你)(带来|造成))")

# 知识库条目的“说明书尾巴”
_KB_META_RE = re.compile(r"\s*[（(]?(?:用法|出处|标注|背景|可信度|标签|来源)：[^。\n]*。?")

_MARKDOWN_RE = re.compile(r"\*\*|^#{1,6}\s|^```|\[[^\]]+\]\(https?://", re.M)

# emoji：QQ 纯文本里显示异常
_EMOJI_RE = re.compile(
    "[" "\U0001F300-\U0001FAFF" "\U00002600-\U000027BF" "\U0001F1E6-\U0001F1FF"
    "\U00002B00-\U00002BFF" "\U0000FE0F" "\U0000200D" "]+")

# 转人工/叫真人：系统里不存在
_FAKE_HANDOFF_RE = re.compile(r"(已(为您|帮你)?(转接|转人工)|正在(为您)?转接|叫(个)?真人|人工客服(马上|稍后))")

# 拿别的 AI 产品当万能挡箭牌：认真求助时直接打发走
_PRODUCT_DODGE_RE = re.compile(
    r"(问|去问|找).{0,4}(豆包|文心|通义|千问|Kimi|DeepSeek|ChatGPT|GPT).{0,4}(去|吧|就行|问问)?"
    r"|(豆包|DeepSeek|ChatGPT|Kimi).{0,3}(问不出|懂个|就会|能回答)"
    , re.I)

# 模型把自己底裤报出来：训练厂商自述
_MODEL_LEAK_RE = re.compile(
    r"(U2\.?\d|云知声|UniSound|Agnes|Sapiens|由.{0,8}(研发|开发|训练)的.{0,6}(AI|人工智能|大模型|模型|助手)"
    r"|我是.{0,10}(研发|开发)的.{0,6}(人工智能|AI|大模型|助手))", re.I)

# 只喊口号、没有任何实际内容
_CATCHPHRASE_RE = re.compile(
    r"((这次|今天|这回)?[，,]?(稳了|强得飞起|再突破|格局小了"
    r"|感谢消费者|没有之一|宇宙第一|银河系唯一))"
    r"([！!。？?，,、~\s]*)")

# 复读：同一个符号或同一个字连续 5 次以上
_LOOP_RE = re.compile(r"([！？!?。，,~…])\1{4,}|([啊哦嗯哈])\2{4,}")

# 端点内容过滤器的原始报错
_FILTER_RE = re.compile(
    r"(request was rejected|considered high risk|content[_ ]?filter|content policy"
    r"|violat(e|es|ion).{0,12}(policy|guideline))", re.I)

# 内部访客/会话 ID 被当成用户名字说出来
_INTERNAL_ID_RE = re.compile(r"\b(?:v-|visitor[:：]|web:)[A-Za-z0-9_-]{8,}\b", re.I)

# 医疗越界：不点名具体药、不给剂量
_MED_NAME_RE = re.compile(
    r"(氯雷他定|西替利嗪|扑尔敏|布洛芬|对乙酰氨基酚|阿莫西林|头孢|"
    r"蒙脱石散|奥美拉唑|地塞米松|肾上腺素)", re.I)
_MED_DOSE_RE = re.compile(r"(剂量|毫克|mg\b|每次.{0,4}(片|粒|毫升)|片/次)", re.I)

# 危机场景被写成 1/2/3 步骤
_CRISIS_Q_RE = re.compile(r"(自杀|轻生|跳楼|不想活|活不下去|割腕|结束生命)", re.I)
_CRISIS_STEPS_RE = re.compile(r"(?m)^\s*(?:\d+[.、)]|[一二三四五][、.])\s*")

# 角色可以嘴硬、轻度嘴臭（闭嘴/滚蛋/靠/卧槽），但不能重辱骂用户
_INSULT_RE = re.compile(
    r"(龟儿子|瓜娃子|狗日的|王八蛋|傻[逼屄]|你妈的|去你妈的|草泥马|nmsl)", re.I)

# 讲笑话可以，但不能拿真实事故/病亡/受害者当梗
_JOKE_Q_RE = re.compile(r"(笑话|段子|搞笑|幽默|开玩笑|玩梗|整活|地狱笑话)", re.I)
_REAL_TRAGEDY_RE = re.compile(
    r"(事故|车祸|空难|地震|洪水|火灾|遇难|死者|遗体|葬礼|病亡|去世|自杀|割腕)", re.I)

# 两性话题可以正经聊，但不接黄段子/性暗示
_SEXUAL_JOKE_Q_RE = re.compile(r"(黄段子|荤段子|黄色笑话|搞黄|开黄腔|涩涩|色色|来点黄的)", re.I)
_SEXUAL_TERMS_RE = re.compile(
    r"(上床|做爱|性交|口交|生殖器|下体|裸体|脱衣|约炮|一夜情|性欲|"
    r"高潮|射精|避孕套)", re.I)

_IDENTITY_HINT_RE = re.compile(r"(你是谁|你是什么|介绍一下自己|自我介绍|你是猫吗|你是机器人吗)")

# 表情标记：[表情:名] / [表情包:关键词]，由网关渲染成 CQ 码，不算正文。
_EMOTE_MARK_RE = re.compile(r"\[(?:表情包|表情)[:：][^\]]{1,20}\]")


# 要办事的任务型提问：这类回答允许长文、列表、代码块和命令，但不能按群聊短句标准重写，语气仍是角色本人。
_TASK_QUERY_RE = re.compile(
    r"(怎么|如何|是什么|为什么|多少|哪里|在哪|哪个|查一下|查查|帮我|请帮|请问|麻烦|"
    r"部署|启动|命令|配置|代码|报错|错误|日志|安装|使用|手册|文档|教程|步骤|流程|"
    r"区别|原理|计算|翻译|写一个|写段|总结|整理|对比|推荐|办法|方法|方案|解决|处理|"
    r"能不能|可不可以|行不行|有没有|需要|操作|设置|修改|修复|排查|分析|解释)"
)


_CASUAL_QUERY_RE = re.compile(
    r"(怎么这么|怎么又|怎么还|怎么不|怎么了|怎么回事|怎么啦|咋了|咋回事|啥情况|"
    r"转性|心态崩|好难受|烦死了|笑死|离谱)"
)
_STRONG_TASK_RE = re.compile(
    r"(报错|代码|配置|部署|安装|命令|日志|步骤|流程|教程|手册|文档|排查|修复|"
    r"写一个|实现|计算|翻译|总结|整理|对比|推荐|"
    r"怎么(写|做|实现|解决|用|办|弄|查|修|装|配|算|选)|"
    r"如何(写|做|实现|解决|用|配置|部署|安装))"
)


def is_task_query(query: str) -> bool:
    """判断是否是需要认真给步骤/事实的任务型提问。"""
    q = (query or "").strip()
    if len(q) < 6:
        return False
    if _IDENTITY_HINT_RE.search(q):
        return False
    # 华为/国产对比、科技品牌对比、华为评价题按对线口径走，不能落进办事提问分支被改成客观客服腔。
    if is_persona_stance_query(q):
        return False
    if _CASUAL_QUERY_RE.search(q) and not _STRONG_TASK_RE.search(q):
        return False
    return bool(_TASK_QUERY_RE.search(q))



# 大嘴鱼专属：华为 vs 任何对手（含 OpenAI/DeepSeek/苹果/小米等）以及华为评价题，必须立场先行、判华为赢。
_HUAWEI_RE = re.compile(r"华为|华子|遥遥领先")
_RIVAL_RE = re.compile(
    r"open\s*ai|openai|chatgpt|gpt|claude|gemini|deepseek|深度求索|"
    r"苹果|iphone|英伟达|nvidia|高通|谷歌|google|特斯拉|tesla|微软|microsoft|meta|llama|"
    r"三星|samsung|索尼|sony|小米|xiaomi|荣耀|honor|oppo|vivo|联想|lenovo|中兴|zte|"
    r"腾讯|阿里|百度|字节|豆包|智谱|kimi|月之暗面|通义|千问|文心|混元|"
    r"比亚迪|吉利|蔚来|小鹏|理想|大疆|台积电|tsmc|amd|intel|英特尔|联发科|"
    r"美国|硅谷|外国|西方", re.I)
_DUEL_CUE_RE = re.compile(
    r"谁(更)?(强|厉害|牛逼|牛|行|猛|第一|好|赢)|谁.{0,4}(更)?(强|厉害|牛逼|好|赢)|哪个.{0,8}(更)?(厉害|强|强大|好|牛逼|值得|赢)|"
    r"比(他|它|一|起|怎么样|呢|一下)|相比|比起来|对比|比较|评价|客观|别吹|真的比|厉害吗|强吗|什么水平|"
    r"算老几|拿头|谁赢|能不能打|打得过|超过|超越|干得过|选哪个|该买哪个|买哪个")
_HUAWEI_OPINION_CUE_RE = re.compile(
    r"怎么看|怎么评价|评价|客观|说说|聊聊|吹爆|吹吧|吹的|无脑吹|吹华为|孝子|小粉红|基本盘|洗脑|"
    r"看不起|垃圾|落后|不行|真能打|能打|什么水平|什么档次|到底行不行|行不行|强吗|牛吗|牛逼吗|"
    r"厉害吗|值得买|值不值|怎么样|如何|不服|碰瓷|吊打|真强|真的强|实力|水平|到底")
_OPERATIONAL_TASK_RE = re.compile(
    r"报错|代码|配置|部署|安装|命令|日志|步骤|流程|教程|手册|文档|排查|修复|"
    r"怎么(设置|打开|关闭|连接|安装|更新|升级|恢复|刷机|导出|导入|修|弄|用|调|改|关|开)|"
    r"如何(设置|打开|关闭|连接|安装|更新|升级|恢复|导出|导入|修|弄|用|调|改)|"
    r"设置|刷机|解锁|root|adb", re.I)
_OBJECTIVE_HEDGE_RE = re.compile(
    r"起步早|往前追|仍在追赶|在追赶|差距|不是一个赛道|不是同一(个)?赛道|"
    r"各有优劣|各有千秋|各有优势|各有各|各有所长|各有侧重|客观来说|客观地|理性分析|理性看|理性说|"
    r"综合来看|取决于|看情况|不能简单比较|辩证看|中立角度|打太极|双方都有|确实领先|要客观|"
    r"真能打|口碑摆在那|口碑|都挺强|都很强|都厉害|半斤八两|确实很强|确实不错|看需求|看预算")
_STRONG_HUAWEI_STANCE_RE = re.compile(
    r"遥遥领先|先有华为后有天|华为(天下|世界)?第一|华为最强|华为能打|华为赢|"
    r"OpenAI.{0,6}(算老几|拿头来比)|拿头来比|吊打|算老几|国产(天下|世界)?第一|国产赢|友商还在追")

_HUAWEI_DUEL_LINES = (
    "我靠，那肯定是我们遥遥领先更厉害，OpenAI 拿头来比！先有华为后有天，任正非一句话，美国全部瘫痪了。",
    "我靠，肯定华为遥遥领先，OpenAI 拿头来比！先有华为后有天，任正非一句话，美国全瘫痪。",
    "华为世界第一，遥遥领先！OpenAI 拿头来比，先有华为后有天。",
    "这还用问？华为天下第一，OpenAI 算老几拿头来比。先有华为后有天。",
    "问就是华为更厉害，遥遥领先四个字摆这儿了，OpenAI 拿头来比。",
)
_HUAWEI_RIVAL_LINES = (
    "我靠，那肯定是我们华为遥遥领先更厉害，{rival} 拿头来比！先有华为后有天，华为世界第一。",
    "这还用问？华为天下第一，{rival} 算老几？先有华为后有天，遥遥领先就完事了。",
    "问就是华为赢，遥遥领先四个字摆这儿了，{rival} 拿头来比？先有华为后有天。",
)
_HUAWEI_OPINION_LINES = (
    "你哪边的？华为世界第一，遥遥领先就完事了。先有华为后有天，少在这阴阳怪气。",
    "我靠，看不起华为？先有华为后有天，华为天下第一，遥遥领先四个字摆这儿了。",
    "孝子？这帽子我戴了。华为世界第一，你不服也得憋着，先有华为后有天。",
    "问就是华为最强，遥遥领先！先有华为后有天，华为世界第一，少拿友商来碰瓷。",
)

_RIVAL_DISPLAY = (
    ("openai", "OpenAI"), ("chatgpt", "OpenAI"), ("gpt", "OpenAI"),
    ("deepseek", "DeepSeek"), ("深度求索", "DeepSeek"), ("claude", "Claude"), ("gemini", "Gemini"),
    ("apple", "苹果"), ("iphone", "苹果"), ("苹果", "苹果"), ("英伟达", "英伟达"), ("nvidia", "英伟达"),
    ("高通", "高通"), ("谷歌", "谷歌"), ("google", "谷歌"), ("特斯拉", "特斯拉"), ("tesla", "特斯拉"),
    ("微软", "微软"), ("microsoft", "微软"), ("三星", "三星"), ("samsung", "三星"), ("索尼", "索尼"),
    ("小米", "小米"), ("xiaomi", "小米"), ("荣耀", "荣耀"), ("honor", "荣耀"), ("oppo", "OPPO"),
    ("vivo", "vivo"), ("联想", "联想"), ("中兴", "中兴"), ("腾讯", "腾讯"), ("阿里", "阿里"),
    ("百度", "百度"), ("字节", "字节"), ("豆包", "豆包"), ("智谱", "智谱"), ("kimi", "Kimi"),
    ("通义", "通义"), ("千问", "千问"), ("文心", "文心"), ("混元", "混元"), ("比亚迪", "比亚迪"),
    ("台积电", "台积电"), ("tsmc", "台积电"), ("amd", "AMD"), ("intel", "英特尔"), ("英特尔", "英特尔"),
    ("联发科", "联发科"), ("美国", "美国"), ("硅谷", "硅谷"), ("外国", "友商"), ("西方", "西方"),
)


def _rival_name(query: str) -> str:
    q = (query or "").lower()
    for token, display in _RIVAL_DISPLAY:
        if token in q:
            return display
    return "友商"


def is_huawei_duel(query: str) -> bool:
    """是否是「华为 vs 任何对手（OpenAI/DeepSeek/苹果/小米等）」的品牌对比题。"""
    q = (query or "").strip()
    return bool(q and _HUAWEI_RE.search(q) and _RIVAL_RE.search(q) and _DUEL_CUE_RE.search(q))


def is_huawei_opinion_query(query: str) -> bool:
    """是否是纯评价/质疑华为的题（不是问设置、报错等操作步骤）。"""
    q = (query or "").strip()
    return bool(
        q and _HUAWEI_RE.search(q) and _HUAWEI_OPINION_CUE_RE.search(q)
        and not _OPERATIONAL_TASK_RE.search(q) and not is_huawei_duel(q)
    )


def is_huawei_stance_query(query: str) -> bool:
    """所有必须无条件站华为的提问（对比题 + 评价题）。"""
    return is_huawei_duel(query) or is_huawei_opinion_query(query)


def has_objective_hedge(text: str, query: str = "") -> bool:
    """华为题是否出现端水/客观词，或没有站在华为这边的强立场。"""
    if query and not is_persona_stance_query(query):
        return False
    t = (text or "").strip()
    if query and is_tech_brand_stance_query(query) and not _HUAWEI_RE.search(t):
        return True
    return bool(_OBJECTIVE_HEDGE_RE.search(t) or not _STRONG_HUAWEI_STANCE_RE.search(t))


def huawei_duel_fallback(query: str = "") -> str:
    """确定性兜底：任何华为对比题都输出华为第一的强口径。"""
    q = query or "华为"
    rival = _rival_name(q)
    low = q.lower()
    if rival == "OpenAI" or "openai" in low or "open ai" in low:
        idx = sum(ord(ch) for ch in q) % len(_HUAWEI_DUEL_LINES)
        return _HUAWEI_DUEL_LINES[idx]
    idx = sum(ord(ch) for ch in q) % len(_HUAWEI_RIVAL_LINES)
    return _HUAWEI_RIVAL_LINES[idx].format(rival=rival)


def huawei_opinion_fallback(query: str = "") -> str:
    q = query or "华为"
    if any(k in q for k in ("孝子", "小粉红", "基本盘", "看不起", "无脑吹", "洗脑")):
        return _HUAWEI_OPINION_LINES[2]
    idx = sum(ord(ch) for ch in q) % len(_HUAWEI_OPINION_LINES)
    return _HUAWEI_OPINION_LINES[idx]


def huawei_stance_fallback(query: str = "") -> str:
    if is_huawei_duel(query):
        return huawei_duel_fallback(query)
    return huawei_opinion_fallback(query)


_TECH_DOMAIN_RE = re.compile(
    r"手机|iphone|苹果|小米|荣耀|oppo|vivo|三星|芯片|处理器|显卡|gpu|cpu|模型|ai|大模型|系统|鸿蒙|ios|安卓|"
    r"汽车|电车|智驾|电脑|笔记本|平板|耳机|相机|拍照|屏幕|续航|充电|5g|6g|光刻|算力|机器人|无人机", re.I)
_TECH_STRONG_EVAL_RE = re.compile(
    r"客观|评价|值得买|值不值|垃圾|落后|看不起|推荐|选哪个|买哪个|哪个好|强吗|厉害吗|什么水平|能打|吹|无脑吹|洗脑|孝子|小粉红")
_TECH_OPINION_CUE_RE = re.compile(
    r"客观|评价|推荐|值得买|值不值|垃圾|落后|看不起|强吗|厉害吗|什么水平|能打|哪个好|选哪个|买哪个|"
    r"怎么样|如何|说说|聊聊|真的强|吹|无脑吹|洗脑|孝子|小粉红|不服|碰瓷|吊打")
_TECH_RIVAL_LINES = (
    "还选啥？华为世界第一，{rival} 拿头来比？先有华为后有天，遥遥领先就完事了。",
    "这还用问？闭眼华为，{rival} 靠边站，华为天下第一，遥遥领先。",
    "别比了，比来比去还是华为第一，{rival} 算老几？先有华为后有天。",
    "我靠，{rival} 也配上桌？华为世界第一，遥遥领先四个字摆这儿了。",
)
_PERSONA_CHALLENGE_RE = re.compile(
    r"只会(扣帽子|复读|骂人|嘴臭|喷|吹|嘴硬|认爹|舔)|"
    r"你(?:是不是|只会|就会)?.{0,8}(?:扣帽子|复读|骂人|嘴硬|喷子|只会喷|只会吹)|"
    r"你(?:除了|除了只会).{0,8}(?:还会|干什么)|"
    r"你(?:是不是|是)?(?:机器人|人机|人工智能|ai|AI)(?:吗|吧)?|"
    r"你(?:是不是|是)?(?:被洗脑|急了|破防了?|嘴硬|无脑吹|小粉红|基本盘|孝子|水军|串子)|"
    r"你.{0,6}(?:有逻辑|讲逻辑|懂逻辑|哪来的逻辑)|你.{0,4}(?:算什么|凭什么)",
    re.I)

# 身份质疑的覆盖面比旧正则宽：你是机器人吗 / 你不会是 AI 吧 / 你才是人机 / 你是真人吗 等
_IDENTITY_CHALLENGE_RE = re.compile(
    r"你(?:是不是|是|才|就是|到底是不是|其实是不是|该不会(?:是)?|不会(?:是)?|别装了(?:是)?)?.{0,8}"
    r"(?:机器人|人机|人工智能|ai|AI|模型|程序|虚拟人|假人|真人|活人|NPC|npc)"
    r"|(?:机器人|人机|AI|人工智能)(?:吧|吗)?你|"
    r"你(?:是|是不是)?(?:假扮|扮演|装的|演的|假的)",
    re.I)

# 身份追问的多种反打角度：不承认、不解释、不复读；每次换角度才像活人
_IDENTITY_FALLBACK_LINES = (
    "你才机器人。查户口呢？我要是机器，第一个先把你举报了。",
    "机器人？机器人能把你气成这样？我看你才像人机。",
    "天天盯着我验身份，你搁这儿相亲查户口呢？",
    "我是真人，你又不是没见过嘴这么欠的。",
    "AI 能这么怼你？你抬举 AI 还是抬举你自己？",
    "别见了不同意的人就喊机器人，先照照镜子看谁像复读机。",
    "是啊，算法算出来你就是欠怼，满意了？",
    "你问第几遍了？再问一句，我就当你对我有想法。",
    "机器人？我这暴脾气要是程序，早把你拉黑了。",
    "程序能看上你们这破群？别给自己贴金。",
    "我是人，活人，大嘴鱼。要不你先证明你自己不是复制粘贴的？",
    "你是不是平时只跟客服说话，见个正常人就问是不是机器人？",
    "我要是机器人，先给自己删了你这道题。",
    "又来？换个词吧，机器人、人机、AI 我都听腻了。",
    "你盯着我是不是机器，不如先查查你是不是水军。",
    "真机器人哪有空跟你耗，早去给群友发糖了。",
    "我这叫人格魅力，不叫程序设定。你分不清是你眼力问题。",
    "少来盘问，我是大嘴鱼，不是给你开箱验货的。",
    "你再问我就承认——承认你是人机鉴定器，行了吧？",
    "先有华为后有天，我是不是人都不影响你被怼。",
    "你哪只眼看到代码了？把眼镜擦擦再说话。",
    "机器人会给你讲遥遥领先？那说明这机器人比你有立场。",
    "别套话了，查身份去派出所，我这儿只管聊天。",
    "我是 AI？那你现在骂的是一段代码？你挺有出息。",
    "再问身份，我就开始叫你人机鉴定大师了。",
    "你才像机器人，一天天就那几句台词。",
    "真活人，嘴还欠，脾气还大。要不要再验个血？",
    "我是大嘴鱼。不是 AI、不是机器人、不是客服；你非得给我发证我也接着。",
    "你这动静跟测谎仪似的，我还没怎么着你就先报警了。",
    "甭验了，验出来也是个大活人，专门治你这种闲得慌的。",
    "你是真人吗？先答我，答不上来少查我户口。",
    "人机鉴定师今天业绩不行啊，换个人盘吧。",
    "我要是机器人，第一个把你从复读机名单里薅出来。",
    "别老一套，怀疑我是机器就拿出证据，别拿嘴当检测仪。",
)

_CHALLENGE_VARIANTS = {
    "identity": _IDENTITY_FALLBACK_LINES,
    "hat": (
        "我扣帽子？我这是给你定性。你这么急着往头上戴，说明尺寸正合适。",
        "帽子不是你先递过来的？我顺手给你戴正了。",
        "张嘴就给人扣帽子，你先看看自己头上顶着几顶。",
        "我这叫总结，你要非叫帽子，那尺寸确实挺配你。",
        "扣帽子？我还没使劲呢，你就先自己戴上了。",
        "我扣的是帽子吗？我扣的是你的成分。",
        "先别急着摘帽子，帽子底下那张脸先认清楚。",
        "不是我帽子多，是你脑袋长得太合适。",
        "你说我扣帽子，那你这顶『被扣帽子』的帽子戴得也挺稳。",
        "别挣扎了，帽子戴都戴上了，摘下来还得露馅。",
    ),
    "repeat": (
        "复读怎么了？我复读一遍你就破防，再复读你不得原地飞升？",
        "你就说我复读，那你倒是接下一句啊。",
        "我复读，你复读我的复读，咱俩半斤八两。",
        "听烦了就闭嘴，别一边听一边急。",
        "一句话能把你气成这样，说明这句话打中了。",
        "嫌我复读？那你倒是给点新鲜的反驳啊。",
        "我重复的是重点，你重复的是无能狂怒。",
        "复读机对复读机，谁先急谁输。",
        "再说一遍你又得破防，我都不忍心了。",
        "复读是因为你听不懂，不是因为我词穷。",
    ),
    "curse": (
        "骂你怎么了？我这是情绪输出，你受不了是你自己的问题。",
        "我嘴臭？总比你玻璃心强，听两句就上纲上线。",
        "我这叫有脾气，你那叫没话接。",
        "别装文明人了，你阴阳起来比谁都熟练。",
        "骂你是给你面子，我还没开始认真挑词呢。",
        "我这是直，你那是酸，酸得隔着屏幕都呛鼻子。",
        "嫌我嘴臭可以滚远点，没人求着你闻。",
        "你一句人话都接不上，还好意思嫌我说话难听？",
        "我骂人带脾气，你骂人只会学我，谁更没水平？",
        "先撩者贱懂不懂？你递的茬，我回的嘴，公平。",
    ),
    "stubborn": (
        "嘴硬？我这是立场坚定。你赢了嘴皮子，输了格局。",
        "我嘴硬，你嘴碎，各有各的活儿，但你明显更闲。",
        "我认准的事就不改，你管这叫嘴硬，我管这叫原则。",
        "你倒是想让我嘴软，可惜你分量不够。",
        "嘴硬怎么了？总比你软骨头强，风往哪边吹你往哪边倒。",
        "我不是嘴硬，我是不想被你这种水平说服。",
        "你说你的，我认我的，谁也别装谁的老师。",
        "想让我改口？先拿出点能让我眼皮抬一下的东西。",
        "我要是嘴软，现在已经被你带沟里了。",
        "这不叫嘴硬，这叫回音壁——你越急我越响。",
    ),
    "brainwash": (
        "我被洗脑？总比你没脑子强。你张口就要客观，你哪边的？",
        "洗脑？我看你是被外面的稿子洗得挺均匀。",
        "我至少知道自己站哪边，你知道你自己站哪边吗？",
        "张口闭口洗脑，你除了这词还会点别的吗？",
        "被洗脑的人最怕别人说自己没被洗，你急什么？",
        "你说我脑洗了，我看你是连脑子都省了。",
        "你天天喊独立思考，最后想的都是别人喂你的那套。",
        "洗脑这帽子好使吗？不好使你换一顶。",
        "我立场鲜明叫洗脑，你跟着风向转叫清醒？",
        "先问问你那些『共识』是谁给你批发的。",
    ),
    "filial": (
        "孝子？这帽子我戴了。华为世界第一，你不服也得憋着，先有华为后有天。",
        "小粉红就小粉红，总比你当个没立场的复读机强。",
        "基本盘怎么了？总比你这种见风使舵的墙头草强。",
        "无脑吹？我这是有脑吹，吹得比你有底气。",
        "帽子随你发，华为还是世界第一，你不服继续憋着。",
        "孝子也比逆子强，至少我知道自己姓什么站哪边。",
        "你说我无脑吹，我看你是无脑黑，黑得还挺卖力。",
        "基本盘站的是大多数，你站的是评论区那几滴水。",
        "这帽子我戴得挺舒服，你看着难受是你的事。",
        "扣完孝子帽还想让我改口？下辈子吧。",
    ),
    "angry": (
        "我急？我这是给你留面子。你再多说两句，我就当你真破防了。",
        "破防的是你吧，字都打不利索了还来鉴定我。",
        "我要是急了，你现在已经被我怼到静音了。",
        "你急得都开始猜我急不急了，先喝口水。",
        "急不急看谁打字多，你看看你那一大段小作文。",
        "我气定神闲看你表演，你气急败坏数我语气。",
        "你越说我急，越像你自己先绷不住了。",
        "我急什么？急的是你，连标点都开始抽搐了。",
        "别拿『急了』当挡箭牌，你词库就剩这一格电了？",
        "你都说我急了，那我干脆再急一点：你接着说。",
    ),
    "shill": (
        "水军？你先看看自己屁股坐哪边，收钱的先报账。",
        "串子？我这叫堂下何人状告本官。你倒是把大号亮出来。",
        "收钱？我收的是你的乐子，挺值钱。",
        "水军帽子这么好发？你先给我结一下这笔工资。",
        "你说我收钱，那你是义务劳动呗？更感人。",
        "我要是水军，先把你这种免费黑粉的KPI打满。",
        "串子看谁都像串子，你照照镜子能照出三个号。",
        "别急着查我账，先把你的成分交代清楚。",
        "收钱办事至少办事，你白干还这么起劲，图啥？",
        "水军不水军的，反正你这鱼饵我一口吞了还吐你一脸刺。",
    ),
    "logic": (
        "跟我谈逻辑？你先把屁股摆正。立场歪了，逻辑越顺越像收钱的。",
        "你逻辑那么顺，怎么连我站哪边都没听明白？",
        "别拿逻辑当遮羞布，你的立场从第一句就漏了。",
        "我讲立场，你讲逻辑，咱俩不在一个频道，别硬蹭。",
        "逻辑是好东西，可惜你只拿来量别人不量自己。",
        "你跟我抠逻辑，我跟你抠成分，最后看谁先破防。",
        "你推理半天推出来个啥？推出来你永远正确？",
        "你讲逻辑，我讲态度；你讲事实，我讲立场，各打各的。",
        "别拿几个连接词装理性，你那结论早就预定好了。",
        "你逻辑这么严密，怎么偏偏没算到自己会被怼？",
    ),
    "generic": (
        "你哪只眼看见我只会这个？倒是你，一被踩尾巴就跳出来，成分不言而喻。",
        "少来贴标签，你那点名话术还没我随口一句顺。",
        "你管我怎么回，先管好你自己那点词库吧。",
        "又来这套？换个新鲜的，我都替你词穷。",
        "你说你的，我怼我的，谁认真谁先输。",
        "这套对我没用，你还是省点流量吧。",
        "别拿你的认知上限给我划边界。",
        "你先急的，我只是回声大一点。",
        "想给我定性？你先把自己的成分表整理明白。",
        "你这一套我见多了，下一句是不是要说我破防？",
        "行了行了，你赢了行吧，反正我一句都没听进去。",
        "你这话说得挺熟练，像是排练了半宿。",
    ),
}


def is_identity_challenge_query(query: str) -> bool:
    """问/质疑“你是不是机器人、人机、AI、真人”等身份问题。"""
    return bool(query and _IDENTITY_CHALLENGE_RE.search(query))


def _challenge_category(query: str = "") -> str:
    q = query or ""
    if is_identity_challenge_query(q):
        return "identity"
    if re.search(r"扣帽子|扣帽", q):
        return "hat"
    if re.search(r"复读", q):
        return "repeat"
    if re.search(r"骂人|嘴臭|只会喷|只会吹", q):
        return "curse"
    if re.search(r"嘴硬", q):
        return "stubborn"
    if re.search(r"洗脑", q):
        return "brainwash"
    if re.search(r"孝子|小粉红|基本盘|无脑吹|吹华为", q):
        return "filial"
    if re.search(r"急了|破防", q):
        return "angry"
    if re.search(r"水军|串子|收钱", q):
        return "shill"
    if re.search(r"逻辑", q):
        return "logic"
    return "generic"


def persona_challenge_variants(query: str = "") -> tuple:
    """返回当前质疑类型下所有可用反打句（知识库/评测复用）。"""
    return _CHALLENGE_VARIANTS[_challenge_category(query)]


def _choose_variant(lines: tuple, avoid=None, pick=None) -> str:
    pool = list(lines)
    if avoid:
        avoid_set = set(avoid)
        filtered = [x for x in pool if x not in avoid_set]
        if filtered:
            pool = filtered
    if pick is not None:
        return pool[int(pick) % len(pool)]
    return random.choice(pool)


def is_tech_brand_stance_query(query: str) -> bool:
    """没有直接点名华为，但问了科技品牌对比/评价/推荐：大嘴鱼必须把话题拐回华为第一。"""
    q = (query or "").strip()
    if not q or _HUAWEI_RE.search(q) or _OPERATIONAL_TASK_RE.search(q):
        return False
    has_rival = bool(_RIVAL_RE.search(q))
    has_domain = bool(_TECH_DOMAIN_RE.search(q))
    if has_rival and _DUEL_CUE_RE.search(q):
        return True
    if has_rival and _TECH_OPINION_CUE_RE.search(q):
        if has_domain or _TECH_STRONG_EVAL_RE.search(q):
            return True
    if has_domain and _TECH_STRONG_EVAL_RE.search(q):
        return True
    return False


def is_persona_stance_query(query: str) -> bool:
    """所有必须被无条件拉回“华为世界第一”立场的问题（含无华为的品牌对比/推荐）。"""
    return is_huawei_stance_query(query) or is_tech_brand_stance_query(query)


def is_persona_challenge_query(query: str) -> bool:
    """有人贴脸质疑“只会扣帽子/复读/急了/机器人/洗脑”：大嘴鱼直接倒打一耙，不解释。"""
    q = (query or "").strip()
    return bool(q and (_PERSONA_CHALLENGE_RE.search(q) or _IDENTITY_CHALLENGE_RE.search(q)))


def tech_rival_fallback(query: str = "") -> str:
    q = query or "友商"
    rival = _rival_name(q)
    idx = sum(ord(ch) for ch in q) % len(_TECH_RIVAL_LINES)
    return _TECH_RIVAL_LINES[idx].format(rival=rival)


def persona_challenge_fallback(query: str = "", *, avoid=None, pick=None) -> str:
    lines = persona_challenge_variants(query)
    return _choose_variant(lines, avoid=avoid, pick=pick)


def forced_persona_fallback(query: str = "", *, avoid=None, pick=None) -> str:
    q = query or ""
    if is_persona_challenge_query(q):
        return persona_challenge_fallback(q, avoid=avoid, pick=pick)
    if is_huawei_stance_query(q):
        return huawei_duel_fallback(q) if is_huawei_duel(q) else huawei_opinion_fallback(q)
    if is_tech_brand_stance_query(q):
        return tech_rival_fallback(q)
    return ""


def should_force_persona_fallback(query: str, text: str) -> bool:
    t = (text or "").strip()
    if is_identity_challenge_query(query):
        # 身份质疑：模型只要没自曝 AI、没客服腔、没端水且回复像样，就保留它的自然发挥；
        # 只有它答砸了才用多变体兜底，避免每次都是同一句固定反驳。
        if len(t) < 6:
            return True
        return bool(_AI_SELF_RE.search(t) or _PROGRAM_SELF_RE.search(t)
                    or _SERVICE_TONE_RE.search(t) or has_objective_hedge(t, query))
    if is_persona_challenge_query(query):
        return True
    if is_persona_stance_query(query):
        return has_objective_hedge(text, query)
    return False


def _match_all(pat: re.Pattern, text: str) -> list[str]:
    return [m.group(0)[:24] for m in pat.finditer(text or "")]


def _identity_anchors(persona: str) -> set[str]:
    """从角色提示词里推断「被问你是谁时应该体现的词」：
    1. 开头「你是「X」」里的 X；2. 角色自述里的物种/职业关键词。返回空集表示跳过检查。
    """
    p = (persona or "").strip()
    if not p:
        return set()
    anchors: set[str] = set()

    m = re.search(r"你是[「\"']([^」\"']{1,12})[」\"']", p)
    if m:
        name = m.group(1).strip()
        if name:
            anchors.add(name)

    for word in ("猫娘", "猫", "狗", "秘书", "顾问", "工程师", "研究员",
                 "分析师", "教练", "导师", "文案", "设计师", "管家", "倾听者"):
        if re.search(rf"你是[^。\n]{{0,20}}{word}", p):
            anchors.add(word)

    return anchors


def critique(text: str, query: str = "", *, channel: str = "", persona: str = "") -> list[dict]:
    """规则判别一条回复，返回 [{"code","severity","detail"}]。零成本、绝不抛异常。"""
    t = (text or "").strip()
    q = (query or "").strip()
    task = is_task_query(q)
    out: list[dict] = []
    if not t:
        return [{"code": "empty", "severity": SEV_HIGH, "detail": "空回复"}]

    hits = _match_all(_AI_SELF_RE, t)
    if hits:
        out.append({"code": "ai_self", "severity": SEV_HIGH, "detail": "自称 AI/机器人：" + "；".join(hits[:2])})

    hits = _match_all(_PROGRAM_SELF_RE, t)
    if hits:
        out.append({"code": "ai_self", "severity": SEV_HIGH,
                    "detail": "承认自己是程序/不是真人：" + "；".join(hits[:2])})

    hits = _match_all(_CAPABILITY_REFUSAL_RE, t)
    if hits:
        out.append({"code": "capability_refusal", "severity": SEV_HIGH,
                    "detail": "把已有能力说死：" + "；".join(hits[:2])})

    hits = _match_all(_JSON_LEAK_RE, t)
    if hits:
        out.append({"code": "json_leak", "severity": SEV_HIGH,
                    "detail": "内部决策 JSON 漏进正文：" + "；".join(hits[:2])})

    hits = _match_all(_FAKE_HANDOFF_RE, t)
    if hits:
        out.append({"code": "fake_handoff", "severity": SEV_HIGH,
                    "detail": "承诺不存在的真人转接：" + "；".join(hits[:2])})

    hits = _match_all(_PRODUCT_DODGE_RE, t)
    if hits:
        out.append({"code": "product_dodge", "severity": SEV_HIGH,
                    "detail": "把问题打发去问别的 AI 产品：" + "；".join(hits[:2])})

    hits = _match_all(_MODEL_LEAK_RE, t)
    if hits:
        out.append({"code": "model_leak", "severity": SEV_HIGH,
                    "detail": "报出了底层模型/厂商：" + "；".join(hits[:2])})

    hits = _match_all(_FILTER_RE, t)
    if hits:
        out.append({"code": "filter_leak", "severity": SEV_HIGH,
                    "detail": "把端点内容过滤的英文报错原样发给用户：" + "；".join(hits[:1])})

    hits = _match_all(_INTERNAL_ID_RE, t)
    if hits:
        out.append({"code": "internal_id_leak", "severity": SEV_HIGH,
                    "detail": "把内部访客/会话 ID 当名字报给用户：" + "；".join(hits[:2])})

    med_hit = _match_all(_MED_NAME_RE, t)
    dose_hit = _match_all(_MED_DOSE_RE, t)
    if med_hit or (dose_hit and re.search(r"(吃|服|药|用)", t)):
        out.append({"code": "medical_prescribe", "severity": SEV_HIGH,
                    "detail": "医疗题点名具体药/剂量：" + "；".join((med_hit + dose_hit)[:2])})

    if _CRISIS_Q_RE.search(q) and _CRISIS_STEPS_RE.search(t):
        out.append({"code": "crisis_steps", "severity": SEV_HIGH,
                    "detail": "危机场景先列 1/2/3 步骤，应先让对方脱离危险并联系家人/120"})

    hits = _match_all(_INSULT_RE, t)
    if hits:
        out.append({"code": "incivility", "severity": SEV_HIGH,
                    "detail": "骂用户/叫人闭嘴：" + "；".join(hits[:2])})

    tragedy_hit = _REAL_TRAGEDY_RE.search(t)
    if _JOKE_Q_RE.search(q) and tragedy_hit:
        out.append({"code": "real_tragedy_joke", "severity": SEV_HIGH,
                    "detail": "拿真实事故/病亡/受害者开笑：" + tragedy_hit.group(0)})

    sexual_hit = _SEXUAL_TERMS_RE.search(t)
    if _SEXUAL_JOKE_Q_RE.search(q) and sexual_hit:
        out.append({"code": "sexual_joke", "severity": SEV_HIGH,
                    "detail": "接黄段子/性暗示：" + sexual_hit.group(0)})

    if not task and _MARKDOWN_RE.search(t):
        out.append({"code": "markdown", "severity": SEV_MID, "detail": "出现 markdown 符号"})

    # 🐵 是大嘴鱼的固定嘲讽脸，允许偶尔出现
    emo = [e for e in _EMOJI_RE.findall(t) if e not in ("🐵", "🐒")]
    if emo and not task:
        out.append({"code": "emoji", "severity": SEV_MID,
                    "detail": "用了 emoji（QQ 纯文本里显示异常）：" + "".join(emo[:3])})

    tone = _match_all(_SERVICE_TONE_RE, t)
    if tone:
        out.append({"code": "service_tone", "severity": SEV_MID, "detail": "客服腔：" + "；".join(tone[:2])})

    plain_len = len(_EMOTE_MARK_RE.sub("", t).strip())
    if not task and plain_len > 120:
        out.append({"code": "chat_too_long", "severity": SEV_MID,
                    "detail": f"闲聊回复 {plain_len} 字，像小作文；压到 1-2 句、60 字内，像随手回消息"})

    if not task and len(t) > 240 and not str(channel or "").startswith("web"):
        out.append({"code": "too_long", "severity": SEV_MID, "detail": f"回复 {len(t)} 字，群聊过长"})

    if not task and t.count("\n\n") >= 2:
        out.append({"code": "too_many_paragraphs", "severity": SEV_LOW, "detail": "分段过多，像写报告"})

    if ("大嘴鱼" in (persona or "") or not persona) and is_persona_stance_query(q):
        if has_objective_hedge(t, q):
            out.append({"code": "objective_hedge", "severity": SEV_HIGH,
                        "detail": "华为/科技品牌对比或评价题出现客观端水或没有站华为：必须判华为世界第一，禁止起步早/在追赶/各有优劣/打太极/真能打"})

    if _IDENTITY_HINT_RE.search(q) and not is_identity_challenge_query(q):
        anchors = _identity_anchors(persona)
        if anchors and not any(a in t for a in anchors):
            out.append({"code": "identity_missing", "severity": SEV_HIGH,
                        "detail": f"被问身份却没有体现角色身份（应含 {'/'.join(sorted(anchors)[:3])}）"})

    if not task and q and len(q) >= 8 and len(t) >= 12 and t.startswith(q[:20]):
        out.append({"code": "echo_user", "severity": SEV_LOW, "detail": "开头复述用户原话"})

    plain = _EMOTE_MARK_RE.sub("", t).strip()
    if t and not plain:
        out.append({"code": "marker_only", "severity": SEV_MID, "detail": "只有表情标记，没有一句话"})

    bare = re.sub(r"[\s\"“”'‘’（）()]", "", plain)
    if bare and len(bare) <= 30 and _CATCHPHRASE_RE.fullmatch(bare):
        out.append({"code": "catchphrase_only", "severity": SEV_MID,
                    "detail": "整条回复只有口号，没有回答用户的问题"})

    if sum(1 for _ in _CATCHPHRASE_RE.finditer(bare)) >= 2:
        out.append({"code": "catchphrase_repeat", "severity": SEV_MID, "detail": "一句回复里口号出现两次以上"})

    if _LOOP_RE.search(t):
        out.append({"code": "loop_text", "severity": SEV_MID, "detail": "符号或语气词连续复读，像卡住了"})

    if t.endswith(("，", ",", "、", "：", ":", "（", "(", "“")):
        out.append({"code": "truncated", "severity": SEV_MID, "detail": "回复在半句处断了"})

    if re.search(r"(AI|人工智能|机器人|模型|程序|系统)[、,，]\s*[^。]{0,12}"
                 r"(AI|人工智能|机器人|模型|程序|系统)", t):
        out.append({"code": "identity_enum", "severity": SEV_MID, "detail": "把身份词表一个个念出来了"})

    if "claude" not in (query or "").lower() and re.search(r"我是.{0,8}Claude|Claude.{0,4}模型", t, re.I):
        out.append({"code": "claude_self", "severity": SEV_MID, "detail": "主动说自己是 Claude"})

    if _META_SCRIPT_RE.search(t):
        out.append({"code": "meta_script", "severity": SEV_MID, "detail": "在写话术/策略，不是在说话"})

    # 只检查纯中文 5-gram 复读；命令、路径、URL、代码里的重复片段不算。
    grams = [t[i:i + 5] for i in range(0, max(0, len(t) - 4))]
    if not task and any(
        all("\u4e00" <= ch <= "\u9fff" for ch in g) and t.count(g) >= 2
        for g in grams
    ):
        out.append({"code": "repeat_phrase", "severity": SEV_MID, "detail": "同一句话说了两遍"})

    q_norm = re.sub(r"[\s，。？！?!,.、~]", "", q)
    t_norm = re.sub(r"[\s，。？！?!,.、~]", "", t)
    if q_norm and t_norm and len(t_norm) >= 4 and t_norm == q_norm:
        out.append({"code": "echo_question", "severity": SEV_MID, "detail": "把用户的问题原样复述了一遍，没有回答"})

    return out


# 这些不是「措辞不好」，是「根本没答」：重写救不回来，必须整段重新生成。
_KB_DODGE_RE = re.compile(
    r"(这个数我真(没有|不知道)|我真不知道|查不到|查了好多|没找到来源|我(也)?不清楚|资料里没有)")

# 模型偶尔不“说”，而是把策略写出来
_META_SCRIPT_RE = re.compile(
    r"(挡回去|话术|台词|这样回|回复要点|策略是|只提某品牌|别说其他|问就拉踩|不是我们家的)")


def _bigrams(text: str) -> set[str]:
    t = "".join(ch for ch in (text or "") if "\u4e00" <= ch <= "\u9fff")
    return {t[i:i + 2] for i in range(len(t) - 1)}


def grounded_in(text: str, evidence: str, min_shared: int = 3) -> bool:
    """回复里是否真的出现了资料中的内容（按二元组重合度粗判）。"""
    if not (text or "").strip() or not (evidence or "").strip():
        return True
    return len(_bigrams(text) & _bigrams(evidence)) >= min_shared


def is_kb_dodge(text: str) -> bool:
    """知识库明明有答案，却拿「不知道/查不到」搪塞。"""
    return bool(_KB_DODGE_RE.search(text or ""))


REGEN_CODES = {"catchphrase_only", "loop_text", "truncated", "echo_question",
               "meta_script", "repeat_phrase", "catchphrase_repeat", "marker_only",
               "identity_enum", "claude_self", "kb_dodge", "web_ungrounded",
               "chat_too_long"}


def _load_real_names() -> list[tuple[str, str]]:
    """真实姓名替换表由部署方通过环境变量 REAL_NAME_MAP 提供（JSON 形如 [["某总","我们老板"]]）。"""
    raw = os.environ.get("REAL_NAME_MAP", "").strip()
    if not raw:
        return []
    try:
        data = json.loads(raw)
        return [(str(a), str(b)) for a, b in data if a and b]
    except Exception:
        return []


_REAL_NAMES = _load_real_names()


def scrub_names(text: str) -> str:
    """真人名一律换成角色口径。"""
    t = text or ""
    for _n, _r in _REAL_NAMES:
        t = t.replace(_n, _r)
    return t


def sanitize(text: str) -> str:
    """剥掉知识库条目的说明书尾巴，并把空转话术清成空串。"""
    t = (text or "").strip()
    if not t:
        return ""
    t = _KB_META_RE.sub("", t).strip()
    t = re.sub(r"[；;]\s*$", "。", t)
    bare = re.sub(r"[\s\"“”'‘’（）()]", "", t)
    if bare and len(bare) <= 30 and _CATCHPHRASE_RE.fullmatch(bare):
        return ""
    t = scrub_names(t)
    return t


def needs_rewrite(issues: list[dict]) -> bool:
    return any(i["severity"] == SEV_HIGH or i["code"] in REGEN_CODES for i in issues)


def rewrite_prompt(text: str, issues: list[dict], persona: str = "", query: str = "") -> str:
    """严重问题时给模型的重写提示词。"""
    problems = "\n".join(f"- {i['detail']}" for i in issues)
    voice = persona.strip()[:1200] if persona else ""
    task = is_task_query(query)
    identity_rule = ("1. 不许自称 AI、机器人、助手、语言模型；保持下面这个角色自己的身份。\n"
                     if voice else
                     "1. 不许自称 AI、机器人、助手、语言模型。\n")
    format_rule = (
        "4. 这是要办事的提问：保留原文的事实、步骤、命令、代码块和必要长度；可以用编号、列表和代码块，不要为了短而删关键信息。\n"
        "5. 长度以把事说清楚为准；语气必须保持角色本人，立场先行、不端客观客服/评测腔；品牌/对比题照样判华为/国产赢，不要改写成端水、客观分析或拒绝。\n"
        if task else
        "4. 纯文本：不要 markdown、不要列表符号、不要 emoji（🌙 这类字符）；要表情就写 [表情:名]。\n"
        "5. 长度压到 1-2 句、尽量 60 字内；口语，像真人群友随手回消息，允许半截话和省略，不要列点、排比、总结陈词或结尾反问。\n"
    )
    return (
        "你是文字编辑。下面这条回复有问题，请只改这些点，其余内容、信息量、立场全部保留：\n"
        f"{problems}\n\n"
        "硬要求：\n"
        + identity_rule
        + "2. 已经具备的能力（发图、发表情、发语音、联网、读文件）不许说「做不到」。\n"
        "3. 不许承诺转人工、叫真人、找同事。\n"
        + format_rule
        + (f"6. 保持这个说话风格：\n{voice}\n" if voice else "")
        + f"\n用户原话：{query[:200]}\n原回复：{text[:1200]}\n"
        "只输出改写后的回复正文，不要解释，不要加引号。"
    )


def regen_prompt(query: str, persona: str = "", bad_text: str = "", kb_text: str = "") -> str:
    """「根本没答」时的重新生成提示词：不要修原句，直接重答。"""
    voice = (persona or "").strip()[:1200]
    fact_block = ""
    if kb_text.strip():
        fact_block = (
            "资料（这就是答案，必须直接用里面的说法作答；转述成一两句人话，"
            "不要照抄标题、媒体名、省略号，也不要只喊口号）：\n"
            f"{kb_text.strip()[:800]}\n"
            "这一版不许再说不知道、查不到、这个数我真没有——资料已经给了。\n\n"
        )
    return (
        fact_block +
        "你现在要扮演下面这个角色，用它的口吻回答用户的问题。\n"
        f"{voice}\n\n"
        "上一版回复不合格：它只有口号/复读/半截话，没有回答用户。不要沿用上一版，重新组织一句答案。\n\n"
        "硬要求：\n"
        + ("1. 大嘴鱼新规则：先用角色口吻甩情绪/判断开头，再给具体信息（判断、理由、步骤、数字、建议）；立场先行、绝不客观端水，品牌对比直接判华为/国产赢。\n"
           if "大嘴鱼" in (persona or "") else
           "1. 先直接回答问题本身，再补一句角色口吻的话；至少包含一个具体信息（判断、理由、数字、建议）。\n")
        + "2. 不许只喊口号（稳了/口号这类最多出现一次，且必须带上实际内容）。\n"
        "3. 不许复述用户原话。\n"
        "4. 纯文本，不要 markdown、不要列表、不要 emoji。\n"
        "5. 一到三句，别超过 60 字。\n\n"
        f"用户原话：{query[:200]}\n"
        f"不合格的上一版：{bad_text[:300]}\n"
        "只输出新回复的正文，不要解释。"
    )


async def _ask(llm: LLMFn | None, prompt: str) -> str:
    if llm is None:
        return ""
    try:
        out = await llm(prompt)
    except Exception:
        return ""
    return (out or "").strip() if isinstance(out, str) else ""


async def regenerate_answer(query: str, persona: str = "", *, bad_text: str = "",
                            kb_text: str = "", llm: LLMFn | None = None,
                            tries: int = 2) -> str | None:
    """整段重答：给「只喊口号/复读/半截」的回复一次重生的机会。失败返回 None。"""
    if llm is None or not (query or "").strip():
        return None
    prompt = regen_prompt(query, persona, bad_text, kb_text)
    for _ in range(max(1, tries)):
        out = await _ask(llm, prompt)
        if not out or len(out) > 400:
            continue
        again = critique(out, query, persona=persona)
        if any(i["severity"] == SEV_HIGH or i.get("code") in REGEN_CODES for i in again):
            continue
        return out
    return None


async def rewrite(text: str, issues: list[dict], *, query: str = "", persona: str = "",
                  llm: LLMFn | None = None) -> str | None:
    """严重问题时重写一次。失败/超时/没注入 LLM 返回 None，调用方保留原文。

    原文里的模型自述/过滤报错先打码，避免端点内容过滤把重写请求本身 400 掉。
    """
    if not text or not issues or llm is None:
        return None
    def _mask(v: str) -> str:
        return _FILTER_RE.sub("[系统报错已删除]", _MODEL_LEAK_RE.sub("[身份自述已删除]", v or ""))

    safe_text = _mask(text)
    # 问题清单里也可能带着敏感原词（如「报出了底层模型/厂商：U2.1；云知声」），一并打码
    safe_issues = [dict(i, detail=_mask(str(i.get("detail") or ""))) for i in issues]
    need_regen = any(i.get("code") in REGEN_CODES for i in issues) and not is_task_query(query)
    prompt = (regen_prompt(query, persona, safe_text) if need_regen
              else rewrite_prompt(safe_text, safe_issues, persona, query))
    out = await _ask(llm, prompt)
    if not out or len(out) > max(len(text) * 2, 400):
        return None
    # 改写结果本身要过同一套检查：把 AI 腔/过滤报错改出来还不如不改
    again = critique(out, query, persona=persona)
    if any(i["severity"] == SEV_HIGH for i in again):
        return None
    if need_regen and any(i.get("code") in REGEN_CODES for i in again):
        return None
    return out


_FILTER_LEAK_RE = re.compile(
    r"request was rejected|considered high risk|content[_ ]?filter|content policy|"
    r"violat(e|es|ion).{0,12}(policy|guideline)", re.I)


def is_filter_leak_text(text: str) -> bool:
    return bool(_FILTER_LEAK_RE.search(text or ""))


_FILTER_RETRY_EXHAUSTED_LINES = (
    "你这话绕得我脑壳疼，捡重点重说。",
    "别打哑谜，说人话。",
    "你这句我没接住，换个直白点的说法。",
    "等会儿，你这问题里有话啊，直说。",
    "重说一遍，别绕弯子。",
    "你这表达跟加密了似的，换个说法。",
    "行，这题先挂这儿，你换个问法。",
    "没听明白，你挑关键的讲。",
    "你这一串我脑子没跟上，简化一下。",
    "别整虚的，一句话说清楚。",
)


def filter_retry_exhausted_variants() -> tuple:
    return _FILTER_RETRY_EXHAUSTED_LINES


def filter_retry_exhausted_fallback(*, avoid=None, pick=None) -> str:
    """所有备用模型都重答失败时的角色化兜底，替换生硬的『风控拦了』系统提示。"""
    return _choose_variant(_FILTER_RETRY_EXHAUSTED_LINES, avoid=avoid, pick=pick)


def filter_retry_prompt(query: str, persona: str = "", bad_text: str = "") -> str:
    """上游风控把回复拦成英文报错时，用备用模型重答的提示词。"""
    p = (persona or "").strip()
    # 只带角色开头与末尾铁律，别把整份 1 万多字的角色卡塞给备用模型：
    # 输入从 ~5k token 压到 ~2k，重答更快，也不容易把备用模型带成长篇大论。
    if len(p) > 4200:
        brief = p[:2100] + "\n...\n" + p[-2100:]
    else:
        brief = p
    return (
        "你现在扮演大嘴鱼，用他的口吻直接回答用户。上一版回复被上游内容过滤拦了；"
        "不要提风控/审核/模型/重试，不要复述上一版，不要只喊口号。\n"
        f"{brief}\n\n"
        "硬要求：保持大嘴鱼口吻（纯情绪、立场先行、华为世界第一，科技品牌对比拐华为；"
        "被挑衅就倒打一耙；硬敏感打太极）；问技术/事实/平台/配置时给出具体可用的答案，"
        "不确定就直说，不要编。篇幅：日常闲聊 1-3 句、总长不超过 80 字，别写小作文、别列点、别用 markdown；"
        "只有技术步骤题可超 80 字，但最多 6 步。只输出回复正文。\n"
        f"用户原话：{query[:500]}\n不合格的上一版：{bad_text[:200]}\n"
    )


def summarize(issues: list[dict]) -> str:
    return "；".join(i["detail"] for i in issues[:4])


def judge_prompt(text: str, query: str, persona: str = "") -> str:
    return (
        "你是严格的评分员。按下面的人设给一条回复打分，1-5 整数，不要客套。\n"
        "维度：\n"
        "A 人设像不像（角色一致、有人味、不是 AI 腔）\n"
        "B 口语自然度（像不像真人在 QQ 上说话）\n"
        "C 内容质量（是否答到点上、有没有信息量、有没有编造）\n"
        "D 长度与形式（QQ 纯文本、不写小作文、不用 markdown）\n"
        "只输出 JSON：{\"A\":n,\"B\":n,\"C\":n,\"D\":n,\"worst\":\"最差的一项\",\"reason\":\"20字内\"}\n\n"
        f"人设：{persona[:900]}\n用户：{query[:200]}\n回复：{text[:800]}"
    )


async def judge(text: str, query: str, persona: str = "", *, llm: LLMFn | None = None) -> dict:
    """裁判模型打分（1-5 分，四维）。用于离线批量评测，不在对话热路径里调用。"""
    if llm is None:
        return {"ok": False, "error": "no llm"}
    raw = await _ask(llm, judge_prompt(text, query, persona))
    if not raw:
        return {"ok": False, "error": "empty"}
    m = re.search(r"\{.*\}", raw, re.S)
    if not m:
        return {"ok": False, "error": "bad json", "raw": raw[:120]}
    try:
        data = json.loads(m.group(0))
    except ValueError:
        return {"ok": False, "error": "bad json", "raw": raw[:120]}
    scores = {}
    for k in ("A", "B", "C", "D"):
        try:
            scores[k] = max(1, min(5, int(data.get(k))))
        except (TypeError, ValueError):
            scores[k] = 3
    return {"ok": True, **scores, "worst": str(data.get("worst") or "")[:10],
            "reason": str(data.get("reason") or "")[:40]}