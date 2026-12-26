#!/usr/bin/env python3
"""BigRobot QQ 活跃保活 v2（已停用，不要重新挂 timer）。

⚠️ 2026-12-26 审计：腾讯 KickedOffLine 不是不活跃导致；定时给自己发私聊
「。」「在」「嗯」本身就是极规律的机械行为痕迹，已从服务器移除 timer。

优化点：
- 真正检查 NapCat 日志里最近 45 分钟是否已有外发消息（群聊/私聊/自聊都算），有就不补信号；
- 发送间隔加入 0~12 分钟随机抖动，避免每天固定在整点发消息的机器节奏；
- 文件锁防两个 timer 实例重叠；--dry-run 可只检查不发送；
- 只在本机 OneBot HTTP（127.0.0.1:5701，token 600 权限）调用 API，不碰群聊。

由 bigrobot-qq-keepalive.timer 每 15 分钟触发一次。
"""
from __future__ import annotations

import argparse
import fcntl
import json
import random
import subprocess
import time
import urllib.request
from pathlib import Path

API = "http://127.0.0.1:5701"
TOKEN_FILE = Path("/etc/bigrobot/keepalive-token")
STATE = Path("/var/lib/bigrobot/qq-keepalive.json")
LOCK = Path("/var/lib/bigrobot/qq-keepalive.lock")
LOG = Path("/var/log/bigrobot/qq-keepalive.log")
SELF_ID = 3876137118
MIN_IDLE = 40 * 60       # 基础间隔 40 分钟
JITTER_MAX = 12 * 60     # 随机再加 0~12 分钟
RECENT_WINDOW_MIN = 45   # 查日志窗口
MESSAGES = ("。", "在", "嗯")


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
        tmp = STATE.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
        tmp.replace(STATE)
    except Exception:
        pass


def recent_outbound() -> bool:
    """NapCat 日志中最近 45 分钟是否有任何“发送 ->”记录。"""
    try:
        r = subprocess.run(
            ["journalctl", "-u", "bigrobot-napcat", "--since", f"{RECENT_WINDOW_MIN} min ago",
             "--no-pager", "-o", "cat", "--grep", "发送 ->", "-n", "1"],
            capture_output=True, text=True, timeout=8,
        )
        return bool(r.stdout.strip())
    except Exception:
        return False


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    LOCK.parent.mkdir(parents=True, exist_ok=True)
    lock_fp = open(LOCK, "w")
    try:
        fcntl.flock(lock_fp, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        log("skip: 已有另一个保活实例在运行")
        return 0

    now = time.time()
    state = load_state()
    last = float(state.get("last_activity") or 0)
    jitter = float(state.get("jitter") or 0)
    due = last + MIN_IDLE + jitter
    if now < due:
        log(f"skip: 未到下次保活时间（约 {int((due - now) // 60) + 1} 分钟后）")
        return 0

    if recent_outbound():
        state["last_activity"] = now
        state["last_natural"] = time.strftime("%Y-%m-%d %H:%M:%S")
        if not args.dry_run:
            save_state(state)
        log("skip: 最近 45 分钟已有外发消息，重置空闲计时")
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

    msg = random.choice(MESSAGES)
    if args.dry_run:
        log(f"dry-run: 可发送自聊活跃信号 {msg!r}")
        return 0
    try:
        res = api("send_private_msg", {"user_id": SELF_ID, "message": msg})
        ok = res.get("status") == "ok" and res.get("retcode") == 0
        if ok:
            state["last_activity"] = now
            state["last_ok"] = time.strftime("%Y-%m-%d %H:%M:%S")
            state["jitter"] = random.randint(0, JITTER_MAX)
            state["count"] = int(state.get("count") or 0) + 1
            save_state(state)
            log(f"ok: 已发送自聊活跃信号 (累计 {state['count']} 次，下次约 {int((MIN_IDLE + state['jitter']) // 60)} 分钟后)")
            return 0
        log(f"warn: 发送失败 retcode={res.get('retcode')} msg={res.get('message') or res.get('wording')}")
        return 1
    except Exception as e:
        log(f"warn: 发送异常 {type(e).__name__}: {e}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
