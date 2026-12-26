# bigrobot-webguard — SSRF 安全网页抓取

从 BigRobot 的 `core/url_guard.py` 与抓取工具边界移植、按 LangBot 插件形态重写的安全抓取插件
（插件名 `badhope/bigrobot-webguard`）。给 LLM 一个 `safe_fetch_url` 工具。

## 拦住什么

- **协议**：只允许 `http` / `https`；拒绝 `file:`、`gopher:`、`data:`、`ftp:` 等。
- **地址**：URL 里不允许带 userinfo（`http://user@host`）、控制字符、畸形端口、超过 2048 字符。
- **DNS 解析**：解析出的**每一个** IP 都必须是公网地址；私有、回环、链路本地、多播、保留、未指定、site-local
  一律拒绝；IPv4-mapped IPv6（`::ffff:127.0.0.1`）会拆出内嵌 v4 再判；IPv6 scope id 先剥掉。
- **云元数据地址单独拉黑**：`169.254.169.254`、`169.254.170.2`、`100.100.100.200`、`fd00:ec2::254`、`metadata.google.internal` 等。
- **重定向**：手动逐跳跟随（最多 `max_redirects` 跳），每一跳都重新过 URL 检查；跳到内网/元数据地址立即中止。
- **响应体**：流式读取、硬上限 `max_bytes`（超出截断并标记）；只接受文本类内容
  （`text/*`、`application/xhtml+xml`、`application/xml`、`application/json`）；HTTP ≥400 直接报错。
- **正文抽取**：`trafilatura` 提正文、`lxml` 解析标题与 HTML 文本（畸形 HTML 不再靠正则硬洗）；RSS 用 `defusedxml` 解析；
  编码按 charset → utf-8 → gb18030 兜底；按 `max_chars` 截断；超时/网络错误兜底返回错误，不抛异常。

## 安装与配置

```bash
lbp install dist/badhope-bigrobot-webguard-0.0.1.lbpkg
pip install -r requirements.txt   # httpx / trafilatura / defusedxml / lxml
```

权限：无（不需要插件存储，也不调用宿主平台 API）。

| 配置项 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `tool_enabled` | boolean | `true` | 是否把 `safe_fetch_url` 工具暴露给模型 |
| `max_chars` | integer | `2000` | 返回正文最大字符数 |
| `max_bytes` | integer | `2000000` | 响应体最大字节数（约 2MB） |
| `max_redirects` | integer | `3` | 最多跟随几跳重定向 |
| `timeout_s` | float | `15` | 单跳请求超时（秒） |

## 工具

`safe_fetch_url(url)` → 返回 JSON 字符串：

```json
{
  "ok": true,
  "url": "原始地址",
  "final_url": "重定向后的最终地址",
  "status": 200,
  "title": "页面标题",
  "text": "正文……",
  "chars": 1234,
  "truncated": false,
  "redirects": 0,
  "content_type": "text/html; charset=utf-8",
  "error": ""
}
```

失败时 `ok=false`，`error` 是中文/英文可读原因（如「地址不是公网地址」「只允许 http/https」「HTTP 403」）。

## 命令（`/webguard`，管理员）

| 子命令 | 别名 | 作用 |
|---|---|---|
| `/webguard` | | 查看抓取护栏状态与配置 |
| `/webguard fetch <url>` | `f` / `test` | 以管理员身份试抓一个地址（走同一套护栏） |

## 测试

```bash
python -m pytest tests -q   # 68 passed
lbp build
```

覆盖：协议/userinfo/控制字符/畸形端口/超长 URL 拒绝、私有/回环/链路本地/多播/保留/IPv4-mapped/元数据地址判定、
DNS 多 IP 任一非公网即拒、重定向逐跳校验与跳数上限、非法跳转协议、非文本 Content-Type、流式字节上限、
HTTP 错误码、超时与网络错误、HTML 正文/标题抽取与编码兜底、插件配置与命令。

## 已知边界

- **DNS 重绑定**：解析校验与实际连接之间仍存在理论上的 TOCTOU 窗口；本插件不做连接层 IP 固定（LangBot 插件协议拿不到 socket）。
  高风险部署建议把出站 DNS 交给可信解析器，或配合网络层防火墙只放行公网。
- 不执行 JavaScript；需要渲染的 SPA 页面只能抓到静态壳。
- 不解析 PDF / 二进制文档。