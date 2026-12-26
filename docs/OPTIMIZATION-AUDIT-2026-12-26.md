# BigRobot 优化与 Bug 审计报告（2026-12-26）

## 范围

审阅了 BigRobot 的 7 个自研插件（actions / emotes / guard / persona / relations / tools / webguard）、3 个运维脚本（qq_watch / qq_keepalive / ws_heal），并在本地跑完 398 个测试；LangBot 本体作为上游框架沿用，不做重写。审计以「找真 bug、去手写通用逻辑、替换成熟库」为主，未改动 QQ 登录态和 NapCat 配置。

## 修掉的真 Bug

1. **计算器返回复数**：`(-1)**0.5` 之前会得到 `ok=True` 和复数结果，序列化后变成 `(...+1j)` 发到群里；现在非实数直接判错。
2. **单位换算输入 NaN/Inf 直接崩**：`convert_units("nan", "m", "cm")` 会抛 `ValueError` / `OverflowError`，插件工具没有兜底；现在先校验有限数字。
3. **表情同义词表重复键**：`EMOTE_SYNONYMS` 里 `"嘲讽"` 写了两次，后一条覆盖前一条，导致「嘲讽」丢了「得意/坏笑/鄙视」这组匹配；已合并。
4. **群友印象删除私聊成员时删错 key**：`forget_member` 对 `person_xxx` 会拼成 `person_person_xxx`，导致 last_speaker 清不掉；已修正。
5. **最近群聊截断时丢最新消息**：超长时从尾部截断，最新几句反而被切掉；现在改为优先保留最新消息。
6. **群名片同步不认对象返回**：`normalize_group_ids` 声明兼容 UserGroup 对象，但只处理 list/dict；已补 `.groups/.data/model_dump()` 分支。
7. **持久化一次失败后永久摆烂**：actions / emotes / guard / persona / relations 的 `_storage_failed` 一旦置 True 就再也不写插件存储；现在每次 persist 仍会重试，成功即复位，失败只在首次刷日志。
8. **审计链缩短上限不裁剪**：`max_audit_entries` 调小后旧记录还留在内存里；现在 `AuditChain.trim()` 立即裁剪并更新 anchor。
9. **自动配奶蛙图可能拿不到用户原话**：`remember_query` 只按 `session_name` 存，回复阶段按 `launcher_type_launcher_id` 取；现在两个键都写。
10. **梗图去重只查最近 50 条**：老条目会被重复加回来；改为全库去重。
11. **联网搜索重定向可绕过 SSRF 校验**：`search_web` 原来 `follow_redirects=True` 一路跟到底；现在逐跳校验重定向目标，并限制响应体大小；顺手补上 `UnsafeUrl` 捕获并修掉 `ET` 残留导致的 NameError。
12. **看门狗告警计数不复位**：QQ 恢复在线后 `alert_count` 没清零，下一轮掉线永远按 30 分钟节奏；已复位；邮件 HTML 字段补转义。

## 用成熟库替换的手写部分

| 位置 | 原来 | 现在 |
| --- | --- | --- |
| `bigrobot-tools/calc.py` | 手写 AST 白名单求值 | `simpleeval`（保留指数/结果上限、只暴露数学函数） |
| `bigrobot-tools/units.py` | 手写单位表 + 温度公式 | `pint` 量纲库 + 中文别名，自动处理量纲和温标偏移 |
| `bigrobot-webguard/fetcher.py` | 正则剥 HTML / 抽标题 | `trafilatura` 提正文、`lxml` 解析标题与 HTML 文本 |
| `bigrobot-webguard/search_web` | 标准库 `ElementTree` | `defusedxml` 解析 RSS，防 XML 攻击 |
| 天气/时间 | `httpx` + 标准库 `zoneinfo` | 保持（已是成熟生态） |

保留手写的部分：群聊防对刷状态机、角色质量规则、表情选择器、审批权限与哈希链审计、SSRF IP 判定。这些是强业务语义或安全边界，没有安全的通用库可一比一替代，改写成通用库反而会引入新行为差异。SSRF 仍有 DNS 重绑定的 TOCTOU 残余风险（解析校验与实际连接分两次解析），已在代码注释中保留现状，后续若要彻底处理需要把连接层固定到已校验 IP。

## 部署与验收

- 线上版本：bigrobot-actions 0.0.8、bigrobot-emotes 0.0.6、bigrobot-guard 0.0.10、bigrobot-persona 0.0.20、bigrobot-relations 0.0.3、bigrobot-tools 0.0.2、bigrobot-webguard 0.0.3。
- 7 个插件全部 `enabled=true`、`status=initialized`；运行时 7 个 worker 正常；QQ 在线、OneBot WS 两条连接、LangBot healthz 200、无 ImportError/Traceback。
- 依赖（`simpleeval`、`pint`、`trafilatura`、`defusedxml`、`lxml`）已装进 LangBot 主虚拟环境；tools/webguard 的依赖说明留在 README，包内不再放 requirements.txt，避免 LangBot 新建隔离环境时访问 PyPI 卡住。
- 本地测试：398 个断言全部通过（actions 58、emotes 59、guard 69、persona 110、relations 26、tools 5、webguard 71）。
