#!/usr/bin/env python3
"""BigRobot QQ 活跃保活：低频自发消息，降低“长期静默账号”被服务端清理的风险。

背景与边界：
- 开源社区（AstrBot/NapCat/暖屿等）常用做法是“手机端挂着 + 固定设备指纹 + 低频活跃”；
- 这里只在本机 OneBot HTTP（127.0.0.1:5701，token 权限 600）上调用 API；
- 每 40 分钟最多发一次“自聊”信号；如果 40 分钟内机器人已经在群里说过话就跳过；
- 不碰群聊、不打扰任何人；QQ 离线时只记录跳过，由 qq_watch.py 负责告警和二维码。

脚本由 bigrobot-qq-keepalive.timer 每 15 分钟触发一次，内部按空闲时长判断。
"""
from __future__ import annotations

import json
import time
import urllib.request
from pathlib import Path

API = "http://127.0.0.1:5701"
TOKEN_FILE = Path("/etc/bigrobot/keepalive-token")
STATE = Path("/var/lib/bigrobot/qq-keepalive.json")
LOG = Path("/var/log/bigrobot/qq-keepalive.log")
SELF_ID = 3876137118
MIN_IDLE = 40 * 60  # 40 分钟内有过外发消息则不补信号


def log(msg: str) -> None:
    line = time.strftime("%Y-%m-%d %H:%M:%S") + " " + msg
    print(line, flush=True)
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def api(action: str, payload: dict | None = None) -> dict:
    token = TOKEN_FILE.read_text(encoding="utf-8").strip()
    data = json.dumps(payload or {}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        f"{API}/{action}", data=data, method="POST",
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + token},
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))


def load_state() -> dict:
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_state(state: dict) -> None:
    try:
        STATE.parent.mkdir(parents=True, exist_ok=True)
        STATE.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def main() -> int:
    now = time.time()
    state = load_state()
    last = float(state.get("last_activity") or 0)
    if now - last < MIN_IDLE:
        left = int((MIN_IDLE - (now - last)) // 60) + 1
        log(f"skip: 最近已有活跃信号，{left} 分钟后再检查")
        return 0
    try:
        st = api("get_status")
        online = bool((st.get("data") or {}).get("online"))
    except Exception as e:
        log(f"skip: OneBot HTTP 不可达 ({type(e).__name__})")
        return 0
    if not online:
        log("skip: QQ 当前离线，等待 qq_watch 告警/登录")
        return 0
    try:
        res = api("send_private_msg", {"user_id": SELF_ID, "message": "。"})
        ok = res.get("status") == "ok" and res.get("retcode") == 0
        if ok:
            state["last_activity"] = now
            state["last_ok"] = time.strftime("%Y-%m-%d %H:%M:%S")
            state["count"] = int(state.get("count") or 0) + 1
            save_state(state)
            log(f"ok: 已发送自聊活跃信号 (累计 {state['count']} 次)")
            return 0
        log(f"warn: 发送失败 retcode={res.get('retcode')} msg={res.get('message') or res.get('wording')}")
        return 1
    except Exception as e:
        log(f"warn: 发送异常 {type(e).__name__}: {e}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
