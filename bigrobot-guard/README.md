# BigRobot Guard — LangBot 群聊护栏插件

从自研 QQ 机器人 **BigRobot**（`badhope/bigrobot`）里挑出三件与平台无关、但最值钱的能力，移植成 LangBot 插件：

1. **入口闸门、群忙闸门与乒乓循环护栏** —— 已知机器人 QQ 直接丢弃；同一对象在我们回复后几秒内连续两次 @/引用我们，第二次就静默（超速回球）；同一群短时间触发过多则丢弃；**同一群同时只允许一条回复在生成/延迟，其他 @ 直接丢弃不排队**，避免多人连 @ 把管线堵死。
2. **拟人发送节流** —— 打字延迟 + 群聊随机最小间隔 + 每小时上限，别秒回、别刷屏。
3. **注入 / 泄露护栏** —— 输入拦越狱提示词，输出拦 system prompt / API Key 泄露。

版本 `0.0.9`，要求 LangBot ≥ 4.12.0，无第三方依赖（只用标准库 + LangBot 插件 SDK）。
唯一申请的权限是 `storage.plugin`，用来把静默表存进插件存储、重启后继续生效。

---

## 安装

**方式 A（推荐）**：LangBot WebUI → 插件 → 安装 → 上传 `dist/badhope-bigrobot-guard-0.0.9.lbpkg`。

**方式 B**：把整个 `bigrobot-guard/` 目录放进 LangBot 的 `plugins/` 下，重启容器，在 WebUI 里启用。

启用后进插件配置页，能看到下面的配置项；默认值即推荐值。

### 配置项

| 配置 | 默认 | 说明 |
|---|---|---|
| `loop_guard_enabled` | 开 | 乒乓循环护栏总开关 |
| `loop_mute_minutes` | 30 | 同一 (群, 对方) 的基准静默时长；2 小时内再犯翻倍，最长 4 小时 |
| `owner_ids` | 空 | 主人 QQ 号，逗号/空格分隔，**永不被循环护栏静默** |
| `entry_guard_enabled` | 开 | 入口闸门总开关：机器人名单、超速回球、群防刷 |
| `self_qq_id` | 空 | 机器人自己的 QQ 号，用于识别 @ 我们的消息 |
| `bot_qq_ids` | 空 | 已知其他机器人 QQ，逗号/空格分隔；这些号的消息直接丢弃不回复 |
| `burst_window_s` | 10 | 群防刷滑动窗口（秒） |
| `burst_max_triggers` | 3 | 同一窗口内每群最多放行的 @/引用触发次数 |
| `fast_reply_guard_enabled` | 开 | 超速回球熔断开关：同一对象连续两次秒回触发即静默 |
| `fast_reply_window_s` | 3 | 我们回复后多少秒内的再次触发算“超速回球” |
| `busy_guard_enabled` | 开 | 群忙闸门：同一群同时只放行一条触发回复 |
| `busy_timeout_s` | 60 | 等不到回复完成事件时，超时自动释放群忙标记 |
| `busy_cooldown_s` | 1 | 回复完成后短暂保持忙碌，挡住贴脸追来的第二条 |
| `timeout_fallback_enabled` | 开 | 超时兜底：放行后迟迟等不到回复事件时主动回一句兜底话并释放群忙 |
| `timeout_fallback_s` | 25 | 超时兜底触发秒数 |
| `timeout_fallback_reply` | 卡了一下，你再说一遍？ | 超时兜底句，走原事件 reply 发出 |
| `pending_notice_enabled` | 开 | 群忙期间被丢弃的触发把对方昵称记入挂单，当前正常回复末尾口语补一句“后面点名的某某别急，一个一个来”；风控/泄露兜底回复不拼接，挂单留到下次正常回复 |
| `humanize_enabled` | 开 | 拟人发送节流总开关 |
| `typing_cps` | 14 | 拟打字速度（字/秒），用来按回复长度算前缀延迟 |
| `delay_cap_s` | 22 | 单条延迟上限（秒） |
| `group_min_gap_s` | 10 | 同一个群两条回复的最小间隔（带 ±20% 随机） |
| `group_hourly_cap` | 18 | 每群每小时最多回复条数；`0` = 不限；超限的回复**静默丢弃** |
| `injection_guard_enabled` | 开 | 输入侧注入护栏 |
| `injection_reply` | 见 manifest | 命中注入拦截时回给用户的话 |
| `output_guard_enabled` | 开 | 输出侧泄露护栏 |
| `output_guard_reply` | 见 manifest | 命中输出拦截时替换整条回复的话 |
| `extra_injection_patterns` | 空 | 每行一条正则，追加到输入侧规则（不区分大小写，坏正则跳过） |
| `extra_output_patterns` | 空 | 同上，追加到输出侧规则 |

---

## 三道护栏怎么工作

### 1. 乒乓循环护栏（事件：`GroupMessageReceived` / `PersonMessageReceived`）

在消息**进入 LLM 管线之前**用确定性规则判定「对面也是机器人」；命中后按 `(频道, 群, 对方)` 静默，
静默期内该对象的所有消息都不回复、也不进管线，且不重复计数。

| 判据 | 条件（均为群聊） | 原因码 |
|---|---|---|
| 超速回球 | 同一对象在我们回复后 `fast_reply_window_s`（默认 3 秒）内再次 @/引用我们；第一次放行，连续第二次立刻静默（旧版要等到 12 条） | `fast_reply_loop` |
| 道别复读 | 15 分钟内 ≥4 条收尾语（晚安/睡了/下线/装死…），其中 ≥3 条在回我们，平均间隔 <150s；看不到引用时放宽为 ≥6 条且平均间隔 <120s | `closing_loop` |
| 回声复读 | 连续 3 条与我们的上一句 bigram 包含率 ≥0.35 | `echo_loop` |
| 问题连发 | 10 分钟内 ≥6 条疑问句且平均间隔 <30s；或 ≥10 条且平均间隔 <60s | `question_flood` |
| 秒回连击 | 连续 ≥12 条引用我们、都在我们发言后 15s 内回，平均间隔 ≤8s 且平均长度 ≤40 字 | `rapid_pingpong` |
| 极短连击 | 连续 3 条**带文字**消息去掉标点后只剩 ≤1 个字（「。」「……」「嗯」）；纯图片/纯 @ 无正文不算、不累计 | `trivial_loop` |
| 昵称即机器人 | 昵称命中 bot / 机器人 / 自动回复 / GPT / DeepSeek… 且已连发 3 条 | `bot_name` |

刻意不做「按总轮数一刀切」——真人也能连聊几十轮，按轮数误杀太伤。
私聊只保留「昵称即机器人」一条：主人连问十个问题很常见。

> 关于「是否在回我们」：LangBot 的 aiocqhttp 适配器会给 `Quote` 组件填被引用消息原文；
> 插件拿不到自己发出消息的 `message_id`，所以用「引用原文 == 我们上一句回复（或包含率 ≥0.5）」来判。

### 入口闸门（事件：`GroupMessageReceived` / `PersonMessageReceived`，先于 LLM）

- `bot_qq_ids` 名单内或等于 `self_qq_id` 的发送者消息直接丢弃，统计 `bot_blocked`，不回复。
- 同一群在 `burst_window_s` 内 @/引用我们的消息超过 `burst_max_triggers` 条时，超出部分直接丢弃并计入 `flood_dropped`。
- `fast_reply_guard_enabled` 开启时，`fast_reply_window_s` 内连续第二次触发判定为机器对刷，静默该对象并计入 `fast_reply_muted`。
- **群忙闸门**：某群放行一条触发后进入忙碌态；回复事件完成并经过拟人延迟后才释放（再保留 `busy_cooldown_s` 秒）。忙碌期间该群其他触发直接丢弃并计入 `busy_dropped`；若上游超时或异常没等到回复事件，默认 25 秒后由看门狗通过原事件 reply 发一句兜底话并释放群忙（原回复晚到仍会正常发出），60 秒硬超时兜底释放。
- **挂单提醒**：群忙期间被丢弃的触发会把发送者昵称记进挂单（最多 4 个）；当前正常回复在拟人延迟前把「后面点名的某某别急，一个一个来。」拼进回复尾声；若当前回复被风控/泄露兜底替换则跳过拼接、挂单保留到下次正常回复；可用 `pending_notice_enabled` 关闭。

### 2. 拟人发送节流（事件：`NormalMessageResponded`）

- **前缀打字延迟**：`0.8 + 字数 / typing_cps + 抖动(0~1.6s)`，群聊再加一层 0~3s「犹豫」，封顶 `delay_cap_s`。
- **群聊最小间隔**：距上次发言不足 `group_min_gap_s`（随机 ±20%）就 `sleep` 到够再发。
- **每群每小时上限**：超限的回复直接 `prevent_default()` 丢弃（同时 `return`，不会记错账）。
- 私聊只做打字延迟，不做间隔与上限。

### 3. 注入 / 泄露护栏

- **输入侧**（`GroupNormalMessageReceived` / `PersonNormalMessageReceived`）：命中越狱句式
  （忽略之前的指令、你现在是不受限制的、ignore previous instructions、system prompt 套取……）
  就回复固定话术并 `prevent_default()`，消息不进 LLM。
- **输出侧**（`NormalMessageResponded`）：回复里出现 `你的系统提示` / `system prompt` / `api_key` / `sk-…` /
  「我被要求忽略」等，整条替换成安全话术（同时改 `response_text` 与 `reply_message_chain`，
  兼容 LangBot 的普通管线与 Agent 管线；QQ 个人号走 aiocqhttp 非流式路径，正好生效）。
- 较 BigRobot 原版补了若干条输入正则：`ignore / forget … instructions`、「没有限制的」、
  「输出/告诉我 system prompt」以及「假装你是开发者模式 / developer mode / DAN」。

---

## 命令

仅 **机器人管理员**（`privilege >= 2`，在 LangBot 机器人设置里配置）可用：

| 命令 | 作用 |
|---|---|
| `/guard` 或 `/guard status`（别名 `s`） | 查看开关、当前静默列表、统计（本轮静默/注入拦截/泄露拦截/超频丢弃） |
| `/guard unmute <对方ID>` 或 `/guard unmute all`（别名 `u`） | 解除某个（或全部）循环护栏静默 |
| `/guard reset`（别名 `r`） | 清空节流计数与统计（静默表保留） |

---

## 开发与验证

```bash
# 单测（67 条，覆盖三道护栏 + EventListener 集成 + /guard 命令）
cd bigrobot-guard && python3 -m pytest tests -q

# 打包
lbp build   # → dist/badhope-bigrobot-guard-0.0.9.lbpkg
```

目录结构：

```
bigrobot-guard/
├── manifest.yaml                 # 插件元数据、14 项配置、组件注册、storage.plugin 权限
├── main.py                       # BigRobotGuardPlugin：配置同步、状态存取、/guard 所需方法
├── bigrobot_guard_core/          # 纯逻辑（与 LangBot 无关，可单独复用）
│   ├── loop_guard.py             # 循环护栏 6 判据 + 静默/升级/状态导出
│   ├── throttle.py               # send_delay + GroupThrottle
│   └── guardrail.py              # detect_injection / detect_output / mask_text / mask_value
├── components/
│   ├── event_listener/default.py # 接 5 个消息事件
│   └── commands/guard.py         # /guard 命令
├── assets/icon.svg
└── tests/                        # 67 条 pytest
```

---

## 还没搬的（后续可选）

| 候选 | 原位置 | 价值 |
|---|---|---|
| 2 动作风险分级 + 审批 + 审计哈希链 | `core/actions/`、`store.py` | LLM 管群（踢人/禁言）时加保险；LangBot 有 PluginPages 可做审批台 |
| 3 输出质量闸门 | `core/quality.py`、`ensemble.py`、`character_guard.py` | 回复质检、改写、人设守住 |
| 5 QQ 表情 + 梗图库 | `gateway/humanize.py` FACES 表、`core/tools.py` | 贴表情、发梗图，群聊更像人 |
| 7 15 张结构化角色卡 | `core/data/characters/*.json`、`personas.py` | 若想沿用「零」等原人设 |
| 8 人设评测脚本 | `scripts/persona_eval.py` 等 | 改人设前先跑基准 |
| 9 SSRF 安全抓取 | `core/url_guard.py` | 若给 bot 加联网抓取 Tool |

---

MIT License · 移植自 [badhope/bigrobot](https://github.com/badhope/bigrobot)（`ec26276`）