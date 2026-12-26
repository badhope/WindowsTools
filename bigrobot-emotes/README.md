# bigrobot-emotes — QQ 表情 · 梗图库 · 拟人分段

从 BigRobot 的 `gateway/humanize.py` 与表情/梗图库相关逻辑移植的 LangBot 插件（v0.0.5，插件名 `badhope/bigrobot-emotes`）。
把模型写出来的「文字表情标记」翻译成 QQ 原生表情组件，把长回复拆成几句像人一样发。

## 做了什么

1. **小黄脸渲染**：73 个 QQ 经典小黄脸（face id 0–337 的高置信度常用项）+ 别名（笑哭→呲牙、捂脸→憨笑、吃鲸→惊讶…）、
   `[表情:#N]` 数字 ID、白名单裸格式 `[得意]`（只有名字在表里才换，其它方括号原样保留）、
   emoji → 对应 QQ 表情（没对应的删掉）、markdown 净化（标题/粗体/代码块/链接等）。
   最终输出的是 LangBot 的 `Face(face_type="face")` / `Image` / `Plain` 组件，**不会把 CQ 码当文本发给协议端**。
2. **梗图库**：`[表情包:关键词]` 从收藏库里按关键词打分挑一张可发送图片（图片 URL / `base64://` / 本地文件读成
   base64 ≤512KB），避开最近 8 条不重复；空关键词/「随便」从最近 60 条里随机。收藏库存插件 KV（去重最近 50、LRU 淘汰），
   容量 `max_emotes`。`mface`（商城表情）能存能检索但明确标为不可发送。
3. **奶蛙捧腹大笑高频机制**：提示词里把 `[表情包:捧腹大笑]` 定为大嘴鱼的“招牌反应”；
   对没有显式表情标记的闲聊回复，插件按 `auto_laugh_prob`（默认 0.28，带笑点/玩梗时 0.98）自动补一张奶蛙捧腹大笑，
   技术/代码/医疗/法律等正经回复跳过。素材库当前内置 57 张奶蛙大笑图（44 张捧腹大笑主力 + 13 张场景变体）与 12 张贴吧经典反应图（滑稽/流汗黄豆/狗头保命/熊猫头）。
4. **模型工具 `bigrobot_search_emote(keyword)`**：让模型在写 `[表情包:关键词]` 之前先查库里有什么关键词、
   哪些条不可发送；同时在 Chat 系统提示末尾追加一段「【表情与梗图】」语法说明（含当前可发送张数）。
5. **拟人分段**：超过 `split_max_chars` 的回复按句子拆成最多 `split_max_parts` 条；`[CQ:...]` 与 `[表情包:...]`
   在切分时受占位保护不被切坏；首条由 LangBot 正常发出，其余气泡后台按 `split_interval_s` 间隔补发，绝不丢内容。

## 安装与配置

```bash
lbp install dist/badhope-bigrobot-emotes-0.0.2.lbpkg
```

权限：`storage.plugin`（收藏库与统计）。无额外第三方依赖。

| 配置项 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `render_enabled` | boolean | `true` | 回复渲染总开关；关闭后完全不动回复原文 |
| `prompt_hint_enabled` | boolean | `true` | 是否在系统提示追加表情标记语法说明 |
| `tool_enabled` | boolean | `true` | 是否暴露 `bigrobot_search_emote` 工具 |
| `split_enabled` | boolean | `true` | 是否把长回复拆成多条 |
| `split_max_chars` | integer | `90` | 每段最大字数（20–500） |
| `split_max_parts` | integer | `3` | 最多拆成几条（1–5），多出的内容并入最后一条 |
| `split_interval_s` | float | `1.2` | 后续气泡发送间隔（0–10 秒） |
| `auto_laugh_enabled` | boolean | `true` | 日常闲聊没写表情包标记时，自动补一张奶蛙捧腹大笑 |
| `auto_laugh_prob` | float | `0.92` | 自动配大笑图的概率（0–1）；回复带笑点/吹牛口头禅时临时 +0.13（上限 0.98），技术/医疗/求助类不自动配 |
| `emote_dir` | string | `''` | 梗图素材根目录（收藏库里相对路径相对于它解析；读成 base64 发送，不要求 NapCat 能访问这个路径） |
| `max_emotes` | integer | `120` | 收藏库容量（1–300），超出淘汰最旧 |

### 标记语法（给模型看的）

- `[表情:得意]`、`[表情:#4]`、`[得意]`（白名单裸写）——小黄脸；
- `[表情包:无语]`——从收藏库挑一张梗图；
- emoji 也会被换掉/清掉，所以提示词里让模型直接写标记即可。

## 命令（`/emote`，管理员）

| 子命令 | 别名 | 作用 |
|---|---|---|
| `/emote` / `status` | `s` | 库状态：渲染/分段开关、容量、可发送张数、统计 |
| `/emote list [条数]` | `ls` | 列出收藏条目（带序号、标签、可发送性） |
| `/emote search <关键词>` | `find` | 按关键词看会命中哪些图 |
| `/emote add <关键词> <URL或本地路径>` | `a` | 添加一张梗图（`http(s)://`、`base64://`、绝对路径或相对 `emote_dir` 的路径） |
| `/emote del <序号>` | `delete` / `rm` | 按序号删除 |
| `/emote import <index.json> [tags.json]` | `imp` | 导入 BigRobot 旧库：索引可为数组或 `{items|emotes: [...]}`，条目 `{kind, summary, data, group}`；缺 `kind` 时以 `[CQ:mface` 开头判为 mface，否则 image；标签文件为 `{data: 标签}` 或 `{标签: [data...]}` |
| `/emote test <关键词>` | `t` | 试一下关键词会挑到哪张图（不发送） |
| `/emote reload` | | 丢弃内存中的库并从插件存储重读 |

## 数据

插件存储键 `bigrobot_emotes_state_v1`：`{version:1, items, tags, stats}`；`library.export()/load()` 负责序列化。

## 测试

```bash
python -m pytest tests -q   # 57 passed
lbp build
```

覆盖：小黄脸解析/别名/数字 ID/emoji/裸格式/markdown 净化、分段与占位保护、梗图库增删查选（同义词、打分、避开最近）、
CQ→MessageChain（Face 的 `face_type` 必须是 `"face"`，否则 SDK `__str__` 会报错）、回复构建、EventListener
（提示注入 / 渲染 / 补发分段）、工具、命令、持久化。

## 已知边界

- `mface`（商城表情）没有可移植的发送路径，检索结果会明确提示不可发送。
- 补发气泡是后台 asyncio 任务，机器人进程重启会丢失未发完的后续气泡。
- 本地图片读成 base64 上限 512KB；更大的图请用 URL。
- 多个插件都监听 `NormalMessageResponded` 时，谁最后改写 `reply_message_chain` 谁生效；建议把本插件排在 `bigrobot-persona` 之后（人设闸门改文本，本插件负责把文本渲染成组件）。
> **运行优先级注意**：线上的 `bigrobot-emotes` 在 `plugin_settings.priority` 里设为 `-10`，保证它在 `bigrobot-guard`（拟人延迟）和 `bigrobot-persona`（改写）之后执行。若优先级与它们相同或更高，补发的第二气泡会在 `NormalMessageResponded` 里抢跑，出现两段话前后颠倒。
