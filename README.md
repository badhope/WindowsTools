# BigRobot

<p align="center">
  <img src="brand/bigrobot-logo.svg" width="128" alt="BigRobot logo" />
</p>

BigRobot 是基于 LangBot 社区版 v4.12.4 定制的群聊机器人工作台：保留 LangBot 的机器人、处理器、知识库、插件、定时任务与可观测能力，并做了中文化、BigRobot 品牌替换，以及一组面向 QQ 群聊场景的安全与拟人化插件。

## 界面预览

![BigRobot 仪表盘](docs/screenshots/dashboard.png)

| 扩展管理 | 梗图示例 |
| --- | --- |
| ![扩展管理](docs/screenshots/extensions.png) | ![梗图示例](docs/screenshots/emotes.png) |

## 核心能力

- **群聊护栏**：入口闸门（机器人 QQ 名单、群短时防刷、超速回球熔断）与群忙闸门（同群同时只放行一条触发回复）、机器人乒乓循环检测、提示词注入拦截、系统提示/密钥泄露拦截、拟人发送节流。
- **动作风控**：31 个平台动作按 L0 / L1 / L2 风险分级，高危动作人工审批，SHA-256 审计哈希链。
- **安全抓取**：`safe_fetch_url` 只允许公网 HTTP/HTTPS，拦截内网地址、云元数据、非 HTTP 协议与重定向绕过；`web_search` 提供必应 RSS 联网搜索。
- **日常工具箱**：`get_weather` 实时天气与 1-3 天预报（Open-Meteo 免 Key）、`get_time` 当前时间、`calculate` 安全计算、`convert_units` 常用单位换算。
- **表情与梗图**：QQ 原生小黄脸渲染、可检索梗图库、长回复拟人分段。
- **角色与质量闸门**：16 张角色卡、人设注入，支持 audit / rewrite / ensemble 输出质量检查。
- **知识库与长期记忆**：LangRAG 混合检索、Chroma 本地向量库、GeneralParsers 文档解析、LongTermMemory 会话级记忆。
- **群友印象**：自动记群昵称与当前说话人，每位群友可用 `/印象` 管理自己的印象卡与外号，聊天前注入紧凑的熟人资料，让大嘴鱼叫得对人、接得住关系。
- **中文界面与品牌**：默认简体中文，登录页、仪表盘、设置面板与扩展页面统一为 BigRobot 视觉。

## 仓库结构

```
bigrobot-guard/       群聊护栏插件
bigrobot-actions/     动作风险分级、审批与审计插件
bigrobot-webguard/    SSRF 安全抓取插件
bigrobot-emotes/      QQ 表情、梗图库与拟人分段插件
bigrobot-persona/     角色卡、人设注入与质量闸门插件
bigrobot-tools/       天气、时间、计算、单位换算日常工具箱插件
bigrobot-relations/   群友印象与认人记忆插件
langbot-deploy/       定制后的 LangBot v4.12.4 应用源码
scripts/              运维辅助脚本（WS 自愈等）
brand/                BigRobot Logo 与图标源文件
assets/emotes/        内置示例梗图
docs/                 使用说明与界面截图
```

每个插件目录下的 `dist/` 保存了可直接安装的 `.lbpkg` 包；修改源码后可在插件目录执行 `lbp build` 重新打包。

## 快速开始

1. 进入 `langbot-deploy/`，按其中的部署说明安装 Python / Node.js 依赖并构建前端。
2. 启动 LangBot：`uv run --no-sync main.py`（首次需要先执行依赖同步）。
3. 打开管理后台，在「扩展 → 添加扩展」中逐个上传 `bigrobot-*/dist/*.lbpkg`，按提示授予插件所需权限。
4. 在「模型配置」中添加自己的 OpenAI 兼容模型供应商与模型；如需本地嵌入，可启用 Chroma 内置嵌入。
5. 在机器人设置中配置管理员，即可使用 `/guard`、`/actions`、`/persona`、`/emote`、`/webguard` 等命令。

更详细的操作与命令说明见 [docs/USAGE.md](docs/USAGE.md)。

## 运维脚本

- `scripts/ws_heal.py`：OneBot 反向 WebSocket 自愈。LangBot 重启后若 NapCat 的 WS 客户端没有自动重连，本脚本通过 NapCat WebUI 的配置接口只把对应 `websocketClients` 开关关掉再打开，**不重启 NapCat、不影响 QQ 登录态**；10 分钟内最多自愈 3 次，QQ 未登录或 LangBot 不健康时只报告不动手。
  - 只检查：`python3 scripts/ws_heal.py --check`
  - 自动自愈：`python3 scripts/ws_heal.py`
  - 可配合 systemd timer 每分钟巡检；默认读取 `/opt/bigrobot/napcat/rootfs/app/napcat/config/webui.json`，可用 `--webui-config`、`--health-url`、`--ws-port` 等参数覆盖。
- `scripts/qq_watch.py`：QQ 登录态看门狗，与 WS 自愈互补。QQ 掉线/等待扫码时读取 NapCat 最新二维码并保存到 `/var/lib/bigrobot/qq-login/qrcode.png`，仅在需要发送告警时刷新二维码并通过 QQ 邮箱 SMTP 发送（环境变量 `QQ_SMTP_HOST`、`QQ_SMTP_PORT`、`QQ_SMTP_USER`、`QQ_SMTP_PASS`、`QQ_ALERT_TO`，不写入仓库）；恢复在线后自动复位，不发重复告警。建议每 45 秒运行一次，凭据放 `/etc/bigrobot/qq-alert.env`（600 权限）。
- `scripts/qq_keepalive.py`：QQ 低频活跃保活。通过本机 OneBot HTTP（`127.0.0.1:5701`，token 存 `/etc/bigrobot/keepalive-token`）按 40~52 分钟随机间隔发一条“自聊”活跃信号；发送前会查 NapCat 日志，最近 45 分钟已有任何外发消息则跳过，QQ 离线时只记录不打扰，由 `qq_watch.py` 负责告警。带文件锁、`--dry-run`，配合 `bigrobot-qq-keepalive.timer` 每 15 分钟检查一次，不碰群聊、不重启 NapCat。

## 插件列表

| 插件 | 说明 |
| --- | --- |
| `bigrobot-guard` | 乒乓循环护栏、拟人节流、提示词注入与泄露护栏 |
| `bigrobot-actions` | 动作注册表、风险分级、人工审批与审计链 |
| `bigrobot-webguard` | 公网安全抓取与 SSRF 防护 |
| `bigrobot-emotes` | QQ 表情渲染、梗图库检索、长回复拟人分段 |
| `bigrobot-persona` | 角色卡、人设注入与回复质量闸门 |
| `bigrobot-tools` | 天气查询、当前时间、安全计算与单位换算 |
| `bigrobot-relations` | 群友昵称/外号/印象卡、群备注、`remember_peer` 模型工具与 prompt 注入 |

## 开发与测试

```bash
# 插件示例
cd bigrobot-guard
python -m pytest tests -q
lbp build

# 前端示例
cd langbot-deploy/web
npm run build
```

## 许可证与致谢

本项目基于 [LangBot](https://github.com/langbot-app/LangBot) 社区版 v4.12.4 修改，遵循 Apache License 2.0；原 LangBot 的版权与许可声明保留在 `LICENSE` 中。BigRobot 品牌标识、中文界面改动与 `bigrobot-*` 插件为本项目新增内容。