# 使用说明

## 默认约定

- 管理后台默认监听本机 `5300` 端口。
- 工作区语言简体中文，时区 `Asia/Shanghai`。
- 品牌为 BigRobot，Logo 源文件位于 `brand/bigrobot-logo.svg`。
- 机器人适配器、模型和知识库按实际部署环境在管理后台配置；仓库不包含密钥、数据库或运行日志。

## 常用插件命令

命令仅机器人管理员可用（在机器人设置中添加管理员）：

| 命令 | 作用 |
| --- | --- |
| `/guard status` | 查看护栏状态与命中统计 |
| `/actions status` / `/actions catalog` / `/actions audit` | 查看动作分级、目录和审计记录 |
| `/webguard` / `/webguard fetch <url>` | 查看防护规则或测试安全抓取 |
| `/emote status` / `/emote list` / `/emote test <词>` / `/emote add <词> <路径或URL>` | 查看或管理梗图库 |
| `/persona status` / `/persona list` / `/persona use <角色>` | 查看和切换角色 |
| `/memory` / `/memory health` / `/memory search <词>` | 查看长期记忆状态与检索 |

## 表情与梗图

- 回复中可使用 `[表情:得意]` 这类标记渲染 QQ 原生小黄脸。
- `[表情包:关键词]` 会从梗图库挑选图片；示例图片在 `assets/emotes/`。
- 部署后可在插件配置里设置 `emote_dir`，再用 `/emote add 关键词 文件名` 入库。

## 模型与安全

- 在「模型配置」中添加 OpenAI 兼容供应商，按需配置主模型与备用模型。
- 免费模型通常有每日额度与限流，建议配置多个可用模型作为 fallback。
- 长期记忆与向量检索可使用本地 Chroma 嵌入，避免把知识库内容发往外部嵌入服务。
- 不建议在群聊中直接开启宿主机代码执行；如需沙箱，请先安装并配置 Docker、nsjail 或 E2B。

## 运维提示

- 首次启动或升级插件后，等待插件运行器完成初始化再调用插件命令。
- 重启服务前先确认旧的插件运行器子进程已退出，避免端口占用。
- 数据库、日志、上传文件与插件存储位于部署环境的 `data/`，不进入版本库。