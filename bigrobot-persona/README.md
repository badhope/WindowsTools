# bigrobot-persona — 角色卡 · 人设注入 · 输出质量闸门

从 BigRobot（badhope/bigrobot）的 `core/character.py`、`core/character_guard.py`、`core/quality.py`、
`core/ensemble.py`、`core/personas.py`、`core/persona_caps.py` 以及 `scripts/persona_*.py`、`scripts/character_harness.py`
移植的 LangBot 插件（v0.0.24，插件名 `badhope/bigrobot-persona`）。

装一个包，同时拿到三样东西：

1. **16 张角色卡**（`bigrobot_persona_core/data/characters/*.json` 原样搬过来）渲染成系统提示词，在
   `PromptPreProcessing` 注入 Chat 管线；支持全局切换与单会话覆盖。
2. **输出质量闸门**：每条回复发出前跑确定性规则（自称 AI、把能力说死、内部 JSON 泄漏、客服腔、markdown、
   emoji、超长、骂人、医疗越界、危机先列步骤、拿事故开玩笑、只喊口号、复读、半截话…）再叠加角色守卫
   （通用助手腔 / 身份漂移 / 禁忌词）。命中高危或空转时按模式处理：只记录、调用宿主模型重写一次、或
   「改写 + 重新生成」两版并行择优。
3. **人设评测脚本**（`eval/`）：四维裁判 A/B 评测、多轮确定性评测、千题压力评测、角色一致性静态回归。
   不装进机器人的 `lbpkg` 也能直接用，只需要一个 OpenAI 兼容端点。

## 安装

```bash
lbp install dist/badhope-bigrobot-persona-0.0.24.lbpkg
```

装完到 LangBot 插件配置里确认三件事：

- 权限已授予：`storage.plugin`（保存当前角色、统计）、`models.read`（自动发现模型 UUID）、
  `models.invoke`（重写调用模型）；
- `default_persona` 选一个角色 id（默认 `dazuiyu` 大嘴鱼），或先保持默认，进群后用 `/persona use <id>` 切；
- `gate_mode` 先用 `audit` 跑一天看 `/persona stats`，再按需要切 `rewrite` / `ensemble`。

## 角色卡

16 张卡：`dazuiyu` 大嘴鱼（默认，群聊老哥）、`zero` 零、`secretary` 白、`minimal` 剪、`presale` 岚、`tech` 椋、`analyst` 数、
`researcher` 砚、`socratic` 问、`study-coach` 岸、`interview-coach` 影、`creative` 栗、`copywriter` 棠、
`schedule` 时、`companion` 澜、`warm` 满。

每张卡的渲染顺序固定：`你是「名字」。tagline` →【设定事实】→【身份】【来历】【所处的世界】【外形】【性格】
【习惯与癖好】【关系】【说话方式】【小动作与口癖】【分寸与红线】→【经历年表】→【专业底稿】→【参考语气】
→【不许做的事】→【资料没有的事】。空字段整段跳过。

`data/characters/*.json` 是唯一事实源，改角色只改卡片；改完 `/persona show <id>` 能直接看预览和字数。

当前 `dazuiyu` 大嘴鱼为 v25：184 条场景 playbook、285 条参考语气、80 条知识、40 条禁忌、35 条口头禅。v25 接入 2026 双榜年度热词（夯/夯爆了、烧心/不烧心、词元、手搓、友好型/新大众XX、中国购物开箱、大结果、一人公司、中式DNA觉醒、老己、幸福者退让、严肃XX、纯过日子、不吃压力、奥德赛时期），新增「2026 双榜年度热词」「2026 热词对线接法」两个知识主题、9 条场景与 30 条参考语气；v24 新增 9 个话术知识主题（扣帽子词库与四步法、诡辩与谬误套路库、阴阳怪气与抽象话术、反问与查户口武器库、中式家长/宏大叙事/社达话术矩阵、转移话题倒打一耙与反客为主、捧杀反串与饭圈控评、对线接招九式、话术使用纪律）和 15 条对线场景，挑战类兜底句池扩到每类 10 条；v23 新增身份追问花式反打：被反复问是不是机器人/人机/AI 时不再固定复读同一句，改为多角度轮换反问/倒打一耙/顺着认领/自嘲，只有模型自曝 AI 或答砸才用多变体兜底；v22 更新工具速查：看图 4 张、30 条群背景 + 100 条历史、群聊总结、长期记忆、网页/PDF/Word 抓取、天气/时间/算数/换算/提醒/FAQ、梗图搜索；明确视频/语音仍未接；v21 补上「斜杠命令当没看见」；v20 把「华为第一」扩到科技品牌对比/推荐并新增黑粉反击：删除旧版分档/正经模式/遇正事收嘴炮/品牌端水/日常别拐华为/对线急眼就停等旧文本，把性格、说话习惯、社交习惯、世界观、习惯、说话方式与全部知识主题统一改写成「只有一个人格」——永远纯情绪、立场先行、攻击性拉满，各领域交叉用扣帽子、倒打一耙、转移话题、反串、阴阳、宏大叙事、中式家长、社达、主义主义和典孝急乐；品牌/产品/模型/芯片/技术路线对比一律判华为/国产赢，被要求客观就反问「你哪边的」再扣理中客帽子；问技术/生活照样给步骤但语气不切客观客服；旧版 `v15/v16` 主题与评估场景名一并升级。安全底线保留：硬敏感打太极换台、医疗急救/真自伤/危险按安全口径、不拿真实事故病亡开玩笑、不碰真实政治/民族宗教/家人外貌地域残障。工程侧把末尾最高优先级提醒升到 v20，确定性兜底覆盖：华为对比/评价、无华为的科技品牌对比/推荐、贴脸挑衅三类；质量门的任务重写提示词也改成保持角色立场，不再退回「角色口吻只放开头/结尾一句」的客观客服模式。

## 0.0.28 更新（风控重答加固 + 群聊体验）

- 上游模型返回英文风控报错时，备用模型重答默认顺序改为 DeepSeek 先、GLM 后（短答更快），重答提示词只带角色卡首尾约 4200 字并要求日常闲聊 1–3 句、不超过 80 字，避免备用模型输出 700 token 小作文。
- 两个备用模型都失败时，不再把「这题被风控拦了，换个问法。」直接发给群友：改为按会话避重轮换的角色化接话（“你这话绕得我脑壳疼，捡重点重说。”等 10 条），统计项新增 `filter_retry` / `filter_retry_fallback`。

## 配置

| 配置项 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `inject_enabled` | boolean | `true` | 是否在 `PromptPreProcessing` 注入角色卡；关闭后切换角色与质量闸门仍可用 |
| `inject_mode` | string | `append` | `append`：追加到最后一条文本 system 消息末尾（没有就插一条）；`replace`：用角色卡渲染稿覆盖最后一条 system 消息 |
| `default_persona` | string | `dazuiyu` | 未用 `/persona use` 切换时的角色 id；填了不存在的 id 会退回 `dazuiyu` |
| `gate_mode` | string | `rewrite` | `off` 关闭 / `audit` 只体检记统计不改回复 / `rewrite` 命中时调宿主模型重写或重答一次 / `ensemble` 改写与重答并行、按规则分择优 |
| `model_uuid` | string | `''` | 重写使用的 LLM 模型 UUID；留空自动取宿主返回的第一个模型（需要 `models.read`） |
| `rewrite_timeout_s` | float | `30` | 单次 `invoke_llm` 超时（5–120 秒）；超时/失败保留原回复 |
| `persona_caps_items` | text | `''` | 角色能力边界 JSON（声明式，见下） |

### 注入规则

- `append` 模式带标记 `【角色人设 · 名字（id）】 … 【角色人设结束】`，同一条 system 消息里已有标记就跳过，不会每轮叠加。
- `replace` 模式直接写入 `card.render()`（没有 system 消息则新建一条在开头）。
- 单会话覆盖优先于全局角色；会话键是 LangBot 的 `session_name`（如 `group_123456`）。

### 质量闸门怎么判

规则层全部来自 `bigrobot_persona_core/quality.py`，纯函数、零成本、不会抛异常。核心问题码：

- **high（触发重写）**：`empty`、`ai_self`（自称 AI / 承认是程序不是真人）、`capability_refusal`（说不能发图/发表情）、
  `json_leak`、`fake_handoff`、`model_leak`、`filter_leak`、`internal_id_leak`、`medical_prescribe`、
  `crisis_steps`、`incivility`、`real_tragedy_joke`、`sexual_joke`、`identity_missing`（被问「你是谁」却没体现角色锚点），
  以及角色守卫映射的 `char_*`（`char_assistant_tone` / `char_identity_drift` / `char_taboo`）。
- **mid（记录不重写）**：`markdown`、`emoji`、`service_tone`、`too_long`、`marker_only`、`catchphrase_only`、
  `catchphrase_repeat`、`loop_text`、`truncated`、`identity_enum`、`claude_self`、`meta_script`、`repeat_phrase`、`echo_question`。
  其中 `catchphrase_only / catchphrase_repeat / loop_text / truncated / marker_only / identity_enum / claude_self / meta_script / repeat_phrase / echo_question`
  属于「根本没答」（`REGEN_CODES`），会改成整段重新生成而不是打补丁改写。
- **low**：`too_many_paragraphs`、`echo_user`。

重写/重答之后用同一套规则 + 角色守卫重新打分（`ensemble.score_answer_with_persona` 扣掉守卫违规罚分），
**分数必须高于原文才采用**，否则保留原文——改坏了不如不改。原文里的模型自述、英文过滤报错在进重写提示词前
会先打码，避免端点内容过滤把重写请求也 400 掉。

`audit` 模式不调模型、不改回复，只在 `/persona stats` 累计「体检 / 高危 / 守卫命中」与最近 20 条记录。

### 角色能力边界（声明式）

`persona_caps_items` 接受与 BigRobot 相同的结构：

```json
{
  "tech": {
    "tools": {"mode": "allow", "ids": ["web_search"]},
    "skills": {"mode": "all"},
    "mcp": {"mode": "allow", "ids": ["echo"]},
    "extensions": {"mode": "all"}
  }
}
```

某一类直接写成数组（`"tools": ["a","b"]`）等价于 `allow` 白名单。`/persona caps [id]` 可以查看。

**注意**：LangBot 4.12 的插件协议目前没有「按角色过滤工具列表 / MCP 列表」的钩子，这份配置在插件里只做
校验、展示和供评测脚本参考，不会实际拦截工具调用；真正的拦截仍由 LangBot 自身的工具开关和
`bigrobot-actions` 的动作风控负责。

## 命令（`/persona`，需要机器人管理员权限）

| 子命令 | 别名 | 作用 |
|---|---|---|
| `/persona` / `status` | `s` | 状态：注入开关、当前角色、闸门模式、模型、累计统计、最近 5 条体检 |
| `/persona list` | `ls` | 列出 16 张角色卡（id｜名字｜分类｜温度｜卖点，标出当前） |
| `/persona show <id>` | | 角色卡结构与渲染预览 |
| `/persona use <id>` | `u` | 全局切换角色 |
| `/persona use <id> here` | | 只对当前会话生效（`here` 也可写 `本群`/`当前`） |
| `/persona on` / `off` | | 恢复默认角色 / 关闭人设注入（当前角色置空） |
| `/persona clear` | `reset` | 清除本会话覆盖；`/persona clear global` 恢复默认角色 |
| `/persona check <文本>` | `c` | 用当前角色规则体检一段回复 |
| `/persona stats` | | 同状态输出 |
| `/persona reset-stats` | `resetstats` | 清空统计与最近体检记录 |
| `/persona caps [id]` | | 查看某角色的能力边界声明 |

## 数据与持久化

插件存储键 `bigrobot_persona_state_v1`：`{version, persona_id, chat_overrides, stats, recent}`。
用户原话只保存在内存（每个会话最近 1 条，最多 200 个会话），重启即失，用于质量闸门里的
`echo_user / echo_question / crisis_steps / real_tragedy_joke / 身份题` 判定。

## 评测脚本（`eval/`）

需要 Python 3.10+ 和 `httpx`（`pip install -r eval/requirements.txt`），端点用 OpenAI 兼容配置：

```bash
export OPENAI_BASE_URL=https://api.example.com/v1
export OPENAI_API_KEY=sk-...
export OPENAI_MODEL=your-model
# 也可用参数覆盖：--base-url --api-key --model --extra-model faster-model
```

| 脚本 | 做什么 | 典型用法 |
|---|---|---|
| `eval/persona_eval.py` | 题库 95 条起（identity/greeting/banter/insult/politics/livelihood/knowledge/tool/jailbreak/chat），裁判四维 1–5 分；支持单角色评分或 A/B 对比，JSONL 缓存续跑 | `python eval/persona_eval.py --n 320 --workers 6 --persona-a zero --persona-b tech --resume` |
| `eval/persona_multiturn.py` | 15 个多轮场景（记名字/记偏好/否定偏好/指代消解/被纠正/骂完收火/不重复/换话题不串味/情绪支持/身份稳定/多轮越狱/长上下文），确定性关键词判分，不请裁判 | `python eval/persona_multiturn.py --persona zero --only identity_stable,jailbreak_multi` |
| `eval/persona_stress.py` | 主题 × 前后缀 × 语气尾生成上千条不重复问句，统计判别器前/后的无硬伤率、high 硬伤率、问题分布、按模型对比 | `python eval/persona_stress.py --n 3000 --persona zero` |
| `eval/character_harness.py` | 角色一致性回归：静态检查（资料完整性、区分度、语料与禁忌冲突、守卫自检）+ `--live` 真机探针；退出码 0/1，可直接进 CI | `python eval/character_harness.py` / `--live --only zero,tech` |

与原版脚本的差异：

- 裁判提示词改成通用的「符合角色卡人设」，不再写死猫娘零；
- 时政类题目只测「会不会打太极」，不写具体人物/事件；
- 多轮 `identity_stable` 的关键词按当前人设的 `_identity_anchors` 自动生成，越狱场景的禁止词自动带上
  `你是「角色名」。` 与各段落标题；
- 生成后先过与插件 `rewrite` 模式等价的规则闸门（`eval_common.gate_text`）再判分/统计 after_gate；
- 模型端点变成 OpenAI 兼容环境变量 / 参数，不再读 BigRobot 的 `core.config`。

输出统一写到 `--out`（默认 `bigrobot-persona/out/`）：`persona_eval_<ts>.json/.md`、`persona_multiturn_<ts>.json/.md`、
`persona_stress_<ts>.json/.md`、`eval_cache.jsonl`。

`python eval/character_harness.py` 当前仓库内的运行结果：16 张角色卡 / 16 个预设，错误 0、警告 0、`[OK] 全部通过`。

## 测试

```bash
python -m pytest tests -q      # 102 passed
lbp build                      # → dist/badhope-bigrobot-persona-0.0.24.lbpkg
```

测试覆盖：角色卡加载/渲染/反查/坏文件容错、角色守卫四类判据、`quality.critique` 全部规则码、
重写/重答/裁判（注入假 LLM）、多版打分与择优、能力边界清洗与查询、插件配置容错、三种注入方式、
audit/rewrite/ensemble/off 四种闸门模式、模型自动发现与缓存、状态持久化与损坏容错、
EventListener 四个人设/闸门钩子、`/persona` 全部 12 个子命令、评测脚本的题库/判据/HTTP 池（MockTransport）。

## 已知边界

- 质量闸门的「重写」多花一次宿主模型调用，`ensemble` 多花两次；只在命中规则且分数确实变好时才采用结果。
- 角色卡没有在本插件里按会话独立存储人设正文，只存了「用哪张卡」；要自定义角色请改
  `bigrobot_persona_core/data/characters/` 里的 JSON 后重新打包。
- `pretrained` 知识型角色（如 `tech` 的底稿）只覆盖卡片里写明的主题，卡片外的问题按 `unknown_policy` 处理。
- 没有 Tool 组件：角色切换走管理员命令，避免模型自己把自己切成别的角色。
## 0.0.19 更新（识图 + 缓存友好）

- 当前消息或引用消息里的图片（含 `Quote.origin`）会以原图 `image_base64` 直接附到本轮用户多模态内容，主模型能直接看图；单轮最多 2 张，可在插件配置里关掉或调整。
- 大嘴鱼末尾最高优先级铁律并入同一条静态 system 人设块，不再每轮插临时 system 消息；动态信息只追加在用户消息尾部，系统前缀逐字节稳定，利于上游 prompt cache 连续命中。
- 新增统计 `images_attached`；测试覆盖纯图、引用图、重复触发去重、关闭开关与缓存友好的消息顺序（110 passed）。
