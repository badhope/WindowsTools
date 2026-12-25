#!/usr/bin/env python3
"""BigRobot OneBot WS 自愈脚本（不重启 NapCat、不影响 QQ 登录态）。

原理：NapCat 作为 OneBot 反向 WS 客户端连到 LangBot（默认 127.0.0.1:2280）。
LangBot 重启后，NapCat 的 WS 客户端有时长时间不重连或不再重连；直接重启
NapCat 会导致 QQ 登录态失效、需要重新扫码。本脚本改为调用 NapCat WebUI 的
配置接口，只把对应 websocket 客户端 enable 关掉再打开，触发它重新拨号。

安全约束：
- 只读 NapCat WebUI token（从本地 webui.json），不打印 token；
- 不调用 QQLogin/RestartNapCat 或 systemctl restart；
- 仅在 LangBot 健康、QQ 已登录、2280 没有 ESTABLISHED 连接时才动手；
- 10 分钟内最多自愈 3 次，避免疯狂重连。

用法：
  python3 ws_heal.py --check     # 只检查，不修改；连接正常返回 0
  python3 ws_heal.py             # 检查并在需要时自愈
  python3 ws_heal.py --force     # 忽略“已连接”判断，强制执行一次开关重连（仅测试用）
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

DEFAULT_WEBUI_CFG = "/opt/bigrobot/napcat/rootfs/app/napcat/config/webui.json"
DEFAULT_HEALTH = "http://127.0.0.1:5300/healthz"
DEFAULT_STATE = "/var/lib/bigrobot/ws-heal.json"
DEFAULT_LOG = "/var/log/bigrobot/ws-heal.log"


def now() -> float:
    return time.time()


def log(msg: str, log_path: str | None = None) -> None:
    line = time.strftime("%Y-%m-%d %H:%M:%S") + " " + msg
    print(line, flush=True)
    if log_path:
        try:
            Path(log_path).parent.mkdir(parents=True, exist_ok=True)
            with open(log_path, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except Exception:
            pass


def langbot_healthy(url: str) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=3) as r:
            return r.status == 200
    except Exception:
        return False


def ws_established(port: int = 2280) -> bool:
    """是否存在到本地 OneBot WS 端口的已建立 TCP 连接（ss，不依赖 ss 输出格式细节）。"""
    try:
        out = subprocess.run(
            ["ss", "-Htn", "state", "established"],
            capture_output=True, text=True, timeout=5,
        ).stdout
    except Exception:
        return False
    needle = f":{port}"
    for line in out.splitlines():
        cols = line.split()
        if len(cols) >= 4 and (cols[3].endswith(needle) or cols[2].endswith(needle)):
            return True
    return False


class NapCatWebUI:
    def __init__(self, base: str, token: str):
        self.base = base.rstrip("/") + "/api"
        self.token = token
        self.credential: str | None = None

    def _call(self, path: str, method: str = "POST", body: dict | None = None, timeout: float = 15) -> dict:
        data = None if body is None else json.dumps(body).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if self.credential:
            headers["Authorization"] = "Bearer " + self.credential
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", "replace")
                return json.loads(raw)
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"HTTP {e.code} on {path}") from e
        except Exception as e:
            raise RuntimeError(f"{type(e).__name__} on {path}: {e}") from e

    def login(self) -> None:
        h = hashlib.sha256((self.token + ".napcat").encode("utf-8")).hexdigest()
        res = self._call("/auth/login", body={"hash": h, "totpCode": ""})
        if not isinstance(res, dict) or res.get("code") != 0:
            raise RuntimeError("WebUI 登录失败")
        cred = (res.get("data") or {}).get("Credential")
        if not cred:
            raise RuntimeError("WebUI 未返回 Credential")
        self.credential = cred

    def login_status(self) -> dict:
        res = self._call("/QQLogin/CheckLoginStatus", body={})
        if not isinstance(res, dict) or res.get("code") != 0:
            raise RuntimeError("读取 QQ 登录状态失败")
        return res.get("data") or {}

    def get_ob11_config(self) -> dict:
        res = self._call("/OB11Config/GetConfig", body={})
        if not isinstance(res, dict) or res.get("code") != 0:
            raise RuntimeError("读取 OB11 配置失败")
        data = res.get("data")
        if not isinstance(data, dict):
            raise RuntimeError("OB11 配置为空")
        return data

    def set_ob11_config(self, config: dict) -> None:
        res = self._call("/OB11Config/SetConfig", body={"config": json.dumps(config, ensure_ascii=False)})
        if not isinstance(res, dict) or res.get("code") != 0:
            raise RuntimeError("写入 OB11 配置失败")


def load_state(path: str) -> dict:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return {"heals": []}


def save_state(path: str, state: dict) -> None:
    try:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def recent_heals(state: dict, window: float = 600.0) -> list[float]:
    t = now()
    return [x for x in state.get("heals", []) if isinstance(x, (int, float)) and t - x < window]


def heal_once(api: NapCatWebUI, ws_port: int, log_path: str | None) -> bool:
    cfg = api.get_ob11_config()
    clients = ((cfg.get("network") or {}).get("websocketClients") or [])
    targets = [c for c in clients if isinstance(c, dict) and str(c.get("url", "")).rstrip("/").endswith(f":{ws_port}/ws")]
    if not targets:
        log(f"heal_skip: 没有找到指向 :{ws_port}/ws 的 websocketClients", log_path)
        return False
    original = [(c.get("name", ""), bool(c.get("enable", False))) for c in targets]
    log("heal_toggle_off: " + ",".join(f"{n}={e}" for n, e in original), log_path)
    # 先关
    for c in targets:
        c["enable"] = False
    api.set_ob11_config(cfg)
    time.sleep(1.2)
    # 再开（重新读取最新配置，避免覆盖期间改动）
    cfg2 = api.get_ob11_config()
    clients2 = ((cfg2.get("network") or {}).get("websocketClients") or [])
    for c in clients2:
        if isinstance(c, dict) and str(c.get("url", "")).rstrip("/").endswith(f":{ws_port}/ws"):
            c["enable"] = True
    api.set_ob11_config(cfg2)
    log("heal_toggle_on", log_path)
    for _ in range(10):
        time.sleep(1.0)
        if ws_established(ws_port):
            log("heal_ok: WS 已恢复", log_path)
            return True
    log("heal_failed: 开关后 WS 仍未连接", log_path)
    return False


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="只检查不修复；连接正常返回0，否则返回2")
    ap.add_argument("--force", action="store_true", help="即使已连接也执行一次开关重连（测试用）")
    ap.add_argument("--webui-config", default=os.environ.get("BIGROBOT_WEBUI_JSON", DEFAULT_WEBUI_CFG))
    ap.add_argument("--health-url", default=os.environ.get("BIGROBOT_HEALTH_URL", DEFAULT_HEALTH))
    ap.add_argument("--state", default=os.environ.get("BIGROBOT_WS_HEAL_STATE", DEFAULT_STATE))
    ap.add_argument("--log", default=os.environ.get("BIGROBOT_WS_HEAL_LOG", DEFAULT_LOG))
    ap.add_argument("--ws-port", type=int, default=int(os.environ.get("BIGROBOT_WS_PORT", "2280")))
    args = ap.parse_args()

    connected = ws_established(args.ws_port)
    healthy = langbot_healthy(args.health_url)
    if args.check and not args.force:
        if not healthy:
            log(f"check: LangBot 未就绪 ({args.health_url})", None)
            return 2
        if not connected:
            log(f"check: :{args.ws_port} 无已建立连接", None)
            return 2
        log(f"check: OK (LangBot 就绪, :{args.ws_port} 已连接)", None)
        return 0

    if connected and not args.force:
        if healthy:
            log(f"ok: LangBot 就绪且 :{args.ws_port} 已连接，无需处理", None)
            return 0
        log("skip: WS 已连接但 LangBot健康检查失败，不处理", args.log)
        return 2

    if not healthy:
        log("skip: LangBot 健康检查失败，等待它启动完成后再自愈", args.log)
        return 2

    try:
        webui = json.loads(Path(args.webui_config).read_text(encoding="utf-8"))
        port = int(webui.get("port", 6099))
        token = str(webui.get("token") or "")
    except Exception as e:
        log(f"skip: 读取 WebUI 配置失败: {type(e).__name__}", args.log)
        return 2
    if not token:
        log("skip: WebUI token 为空", args.log)
        return 2

    state = load_state(args.state)
    recent = recent_heals(state)
    if not args.force and len(recent) >= 3:
        log("backoff: 10 分钟内已自愈 3 次，暂停以免反复开关", args.log)
        return 5

    api = NapCatWebUI(f"http://127.0.0.1:{port}", token)
    try:
        api.login()
        st = api.login_status()
    except Exception as e:
        log(f"skip: NapCat WebUI 不可用或登录失败: {e}", args.log)
        return 2
    if not st.get("isLogin") or st.get("isOffline"):
        log(f"skip: QQ 未在线 (isLogin={st.get('isLogin')}, isOffline={st.get('isOffline')})，需要人工扫码，不重启 NapCat", args.log)
        return 3

    if args.check:
        log(f"check: QQ 在线但 :{args.ws_port} 无连接（可运行本脚本自愈）", None)
        return 2

    try:
        ok = heal_once(api, args.ws_port, args.log)
    except Exception as e:
        log(f"heal_error: {type(e).__name__}: {e}", args.log)
        return 1
    state["heals"] = recent + [now()]
    save_state(args.state, state)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())