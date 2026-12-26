# bigrobot-actions — 动作风险分级 · 审批 · 审计哈希链

从 BigRobot 的动作风控层（`core/actions/*`）移植的 LangBot 插件（v0.0.7，插件名 `badhope/bigrobot-actions`）。
给 LLM 的平台调用装上「先分级、再判权、危险动作人工批、全程可校验」四道闸。

## 做了什么

- **动作注册表（31 个）**：把 LangBot 4.12 aiocqhttp 适配器实际支持的平台 API 整理成动作，按风险分三档：
  - **L0 只读（17）**：`now`（本地时间）、`get_login_info`、`get_status`、`get_version_info`、`get_group_list`、
    `get_group_info`、`get_group_member_list`、`get_group_member_info`、`get_group_honor_info`、`get_friend_list`、
    `get_user_info`、`get_message`、`get_forward_msg`、`get_image`、`get_record`、`can_send_image`、`can_send_record` 等；
  - **L1 可逆写（10）**：`send_message`、`delete_message`、`send_group_forward_msg`、`mute_member`、`unmute_member`、
    `set_group_card`、`set_group_name`、`set_group_whole_ban`、`approve_friend_request`、`approve_group_invite`；
  - **L2 破坏性（4）**：`kick_member`、`leave_group`、`set_group_admin`、`set_group_special_title`。
- **参数白名单**：每个动作只透传声明的参数，多余字段丢弃并在审批单里记 `dropped`。
- **授权判定**：
  - 取「部署档位」与「触发者档位」的较小值作为有效档位（T0 只读 / T1 辅助 / T2 运营 / T3 自治，T3 还要 `allow_tier3`）；
  - L0 永远放行；L2 必须 `l2_enabled` 打开 **并且** 进审批（`leave_group` 无论如何都强制审批）；
  - 被授权 QQ 按部署档位放行 L1；陌生 QQ 触发 Agent 时只读；Agent 在 T1 只允许 `t1_allowlist` 里的动作（默认只有 `send_message`）。
- **审批单**：`pending → executing → executed / failed / denied / expired`；带参数摘要 `params_digest`，
  批准前校验状态、过期时间和摘要是否被改（防「先批 A、后换成 B」）；批准是一次性的，先置 `executing` 再执行。
- **审计哈希链**：`action.denied / action.invalid / action.pending_approval / approval.approved / approval.denied /
  approval.expired / approval.tampered / action.executing / action.executed / action.failed` 全部按
  `sha256(prev_hash + 记录)` 串链存插件 KV，`/actions audit --verify` 可校验链是否被改动。

## 安装与配置

```bash
lbp install dist/badhope-bigrobot-actions-0.0.7.lbpkg
```

权限：`storage.plugin`、`bot.read`、`bot.platform_api`、`bot.message.send`。其中 `bot.read` 用于群名片同步时列出机器人列表；安装后需在插件权限页确认授予全部声明的权限（或通过 `PUT /api/v1/plugins/badhope/bigrobot-actions/permissions` 带 `confirm=true` 确认）。

| 配置项 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `tool_enabled` | boolean | `true` | 是否把 `bigrobot_action` 工具暴露给模型 |
| `deployment_tier` | integer | `1` | 部署档位 T0–T3；T3 仍需 `allow_tier3=true` 才生效，否则按 T1 |
| `allow_tier3` | boolean | `false` | 显式解锁 T3 自治 |
| `authorized_qq` | string | `''` | 被授权 QQ，逗号/空格/分号分隔；可放行 L1 |
| `t1_allowlist` | string | `send_message` | T1 档位 Agent 可用的动作，逗号分隔 |
| `l2_enabled` | boolean | `false` | L2 总开关；关闭时 L2 一律拒绝（不是进审批） |
| `auto_sync_group_card` | boolean | `true` | 启动后自动把各 QQ 群机器人群名片改成 `group_card_name`（做过一轮即记住；失败群不反复刷，避免机械 API 痕迹） |
| `group_card_name` | string | `大嘴鱼` | QQ 群名片名称 |
| `approval_ttl_s` | integer | `300` | 审批单有效期（秒） |
| `max_audit_entries` | integer | `2000` | 审计只保留最近 N 条（链式哈希仍连续） |

**第一次用建议**：保持 `deployment_tier=1`、`l2_enabled=false`，先跑 `/actions catalog` 和 `/actions whoami` 看判定；
确认要放行 L2 再开 `l2_enabled`。

## 命令（`/actions`，管理员）

| 子命令 | 别名 | 作用 |
|---|---|---|
| `/actions` / `status` | `s` | 风控状态：动作数、档位、L2 开关、被授权 QQ、白名单、待审批/审计条数 |
| `/actions catalog` | `list` / `ls` | 列出 31 个动作与风险等级 |
| `/actions pending` | `p` | 列出待审批单（ID / 动作 / 风险 / 摘要 / 过期时间） |
| `/actions approve <ID>` | `a` | 批准并一次性执行 |
| `/actions deny <ID> [原因]` | `d` | 拒绝 |
| `/actions audit [条数 \| --verify]` | `log` | 查看审计尾部 / 校验哈希链 |
| `/actions run <动作名> [JSON 参数]` | `r` | 以管理员身份手动走一遍风控执行 |
| `/actions sync-cards [名字]` | `cards` / `group-cards` | 通过 aiocqhttp 平台 API 给所有群重设机器人群名片（新加群后可用） |
| `/actions whoami` | `id` | 查看当前触发者在本风控里的身份与权限 |

## 数据

插件存储键 `bigrobot_actions_state_v1`：`{version:1, approvals, audit}`（策略不落盘，始终以插件配置为准）；`bigrobot_actions_card_sync_v1` 存最近一次群名片同步结果。
`export_state/import_state` 可用于备份迁移。

## 测试

```bash
python -m pytest tests -q   # 58 passed
lbp build
```

覆盖：注册表 31 动作与参数清洗、策略判定矩阵、审批生命周期与篡改检测、哈希链校验、审计脱敏、
执行器（local/adapter/raw/send）、插件配置、工具调用、命令。

## 已知边界

- 依赖 `call_platform_api` 的 aiocqhttp 适配器；换到不支持的平台适配器时 raw 动作会失败并记审计。
- 审计存插件 KV，容量受 `max_audit_entries` 限制；需要长期归档请从 KV 导出。
- 审批命令只在聊天里由管理员处理，没有 Web 管理页。