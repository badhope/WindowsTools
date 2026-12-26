# bigrobot-tools

BigRobot（QQ 群聊机器人）的日常工具箱插件，给大嘴鱼补上几项真能干活的轻量能力：

| 工具 | 作用 | 实现 |
| --- | --- | --- |
| `get_weather` | 查城市实时天气 + 未来 1-3 天预报 | Open-Meteo 地理编码 + 天气预报，免 Key |
| `get_time` | 当前日期、时间、星期 | Python `zoneinfo`，默认 `Asia/Shanghai` |
| `calculate` | 安全数学计算 | `simpleeval` 安全求值（指数/结果限额），不执行任意代码 |
| `convert_units` | 常用单位换算 | `pint` 量纲库 + 中文别名（长度/重量/面积/体积/速度/数据量/时间/温度） |

## 配置

- `weather_enabled`：是否开启天气工具（默认开）
- `default_timezone`：默认时区（默认 `Asia/Shanghai`）
- `timeout_s`：天气接口超时秒数（默认 12）

## 测试

```bash
PYTHONPATH=. pytest -q tests/
```

## 依赖

- `httpx`（天气查询）
- `simpleeval`（计算器）
- `pint`（单位换算）
