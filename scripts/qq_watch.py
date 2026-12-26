#!/usr/bin/env python3
"""BigRobot QQ 登录态看门狗（不改 QQ 登录态，只检测/刷新二维码/发邮件告警）。

告警策略（v2，防刷屏）：
- 一次离线事件最多发 1 封带二维码的邮件；若一直拿不到二维码，则最多再发 1 封
  “需要人工处理”的邮件，之后不再重复发信，直到 QQ 恢复在线。
- RefreshQRCode 每 180 秒最多尝试一次，连续失败 3 次后停止尝试，避免把 QQ 登录服务打爆。
- 只有二维码文件确实是新的（<= 10 分钟）才随信附上。
"""
from __future__ import annotations

import html as _html
import json
import os
import shutil
import smtplib
import ssl
import sys
import time
from email.message import EmailMessage
from pathlib import Path

sys.path.insert(0, "/opt/bigrobot/ops")
from ws_heal import NapCatWebUI  # noqa: E402

WEBUI_CFG = Path("/opt/bigrobot/napcat/rootfs/app/napcat/config/webui.json")
QR_SRC = Path("/opt/bigrobot/napcat/rootfs/app/napcat/cache/qrcode.png")
QR_DIR = Path("/var/lib/bigrobot/qq-login")
QR_DST = QR_DIR / "qrcode.png"
STATUS_FILE = QR_DIR / "status.json"
STATE_FILE = Path("/var/lib/bigrobot/qq-watch-state.json")
LOG_FILE = Path("/var/log/bigrobot/qq-watch.log")
QR_MAX_AGE_S = int(os.environ.get("QQ_QR_MAX_AGE_S", "600"))
QR_REFRESH_MIN_INTERVAL_S = int(os.environ.get("QQ_QR_REFRESH_MIN_INTERVAL_S", "180"))
QR_REFRESH_MAX_FAILS = int(os.environ.get("QQ_QR_REFRESH_MAX_FAILS", "3"))


def log(msg: str) -> None:
    line = time.strftime("%Y-%m-%d %H:%M:%S ") + msg
    print(line, flush=True)
    try:
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def load_state() -> dict:
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_state(state: dict) -> None:
    try:
        STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = STATE_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
        tmp.replace(STATE_FILE)
    except Exception as e:
        log(f"state_write_err {type(e).__name__}")


def send_alert_email(status: dict, qr_path: Path | None) -> bool:
    host = os.environ.get("QQ_SMTP_HOST", "smtp.qq.com")
    port = int(os.environ.get("QQ_SMTP_PORT", "465"))
    user = os.environ.get("QQ_SMTP_USER", "")
    password = os.environ.get("QQ_SMTP_PASS", "")
    to = os.environ.get("QQ_ALERT_TO", user)
    if not (user and password and to):
        log("alert_skip: SMTP 未配置")
        return False
    has_qr = bool(qr_path and qr_path.exists())
    msg = EmailMessage()
    msg["Subject"] = "大嘴鱼 QQ 掉线了，扫码就能回来" if has_qr else "大嘴鱼 QQ 掉线了，暂时没拿到新二维码"
    msg["From"] = user
    msg["To"] = to
    body = (
        "大嘴鱼 QQ 登录态掉了（腾讯踢下线或登录失效）。\n\n"
        f"时间：{time.strftime('%Y-%m-%d %H:%M:%S')}\n"
        f"登录阶段：{status.get('loginPhase')}\n"
        f"登录错误：{status.get('loginError') or '无'}\n\n"
        + ("请用大嘴鱼 QQ（3876137118）扫邮件里的二维码（或打开下面的登录链接）。\n"
           "二维码约 2 分钟过期；过期后需要重新扫码，一次离线事件只发这一封带码邮件。\n\n"
           if has_qr else
           "这次 QQ 登录服务没有返回新二维码（RefreshQRCode 超时/失败），需要人工接管或重启协议端。\n\n")
        + f"登录链接：{status.get('qrcodeurl') or ''}\n"
    )
    msg.set_content(body)
    if has_qr:
        data = qr_path.read_bytes()
        html = (
            "<html><body><p>大嘴鱼 QQ 登录态掉了。</p>"
            f"<p>时间：{time.strftime('%Y-%m-%d %H:%M:%S')}<br>"
            f"阶段：{_html.escape(str(status.get('loginPhase') or ''))}<br>"
            f"错误：{_html.escape(str(status.get('loginError') or '无'))}</p>"
            "<p>请用大嘴鱼 QQ（3876137118）扫下面这个码：</p>"
            '<p><img src="cid:qq-login-qr" alt="QQ login QR" width="300"></p>'
            f"<p>登录链接：{_html.escape(str(status.get('qrcodeurl') or ''))}</p></body></html>"
        )
        msg.add_alternative(html, subtype="html")
        msg.get_payload()[1].add_related(data, maintype="image", subtype="png", cid="<qq-login-qr>")
    try:
        ctx = ssl.create_default_context()
        with smtplib.SMTP_SSL(host, port, timeout=20, context=ctx) as s:
            s.login(user, password)
            s.send_message(msg)
        log("alert_sent ok" + (" (with qr)" if has_qr else " (no qr)"))
        return True
    except Exception as e:
        log(f"alert_failed {type(e).__name__}: {str(e)[:120]}")
        return False


def refresh_qr(api: NapCatWebUI, status: dict) -> dict:
    try:
        res = api._call("/QQLogin/RefreshQRCode", body={})
        log("qr_refresh " + json.dumps(res, ensure_ascii=False)[:180])
        time.sleep(1.5)
        return api.login_status()
    except Exception as e:
        log(f"qr_refresh_failed {type(e).__name__}: {str(e)[:120]}")
        return status


def _fresh_qr(now: float) -> bool:
    try:
        return QR_SRC.exists() and (now - QR_SRC.stat().st_mtime) < QR_MAX_AGE_S
    except Exception:
        return False


def main() -> int:
    try:
        webui = json.loads(WEBUI_CFG.read_text(encoding="utf-8"))
        api = NapCatWebUI(f"http://127.0.0.1:{int(webui.get('port', 6099))}", str(webui.get("token", "")))
        api.login()
        status = api.login_status()
    except Exception as e:
        log(f"webui_error {type(e).__name__}: {str(e)[:120]}")
        return 2

    now = time.time()
    state = load_state()
    online = bool(status.get("isLogin")) and not bool(status.get("isOffline"))

    if online:
        if state.get("episode_offline_since"):
            log("recovered: QQ 已重新在线")
        state["episode_offline_since"] = None
        state["alert_count"] = 0
        state["alerted_episode"] = False
        state["alert_had_qr"] = False
        state["last_alert_ts"] = 0
        state["qr_refresh_fail_count"] = 0
        state["last_seen_online_ts"] = now
        save_state(state)
        try:
            QR_DIR.mkdir(parents=True, exist_ok=True)
            STATUS_FILE.write_text(json.dumps({**status, "checked_at": now}, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass
        log("ok: QQ 在线")
        return 0

    if not state.get("episode_offline_since"):
        state["episode_offline_since"] = now
        state["alerted_episode"] = False
        state["alert_had_qr"] = False
        state["qr_refresh_fail_count"] = 0
        log("offline_detected " + json.dumps(status, ensure_ascii=False)[:300])

    # 限频刷新二维码：每 3 分钟最多一次，连续 3 次失败后不再刷，等人工处理。
    need_refresh = (not status.get("qrcodeurl")) or ("过期" in str(status.get("loginError") or ""))
    fail_count = int(state.get("qr_refresh_fail_count") or 0)
    last_refresh = float(state.get("last_qr_refresh_ts") or 0)
    if need_refresh and fail_count < QR_REFRESH_MAX_FAILS and now - last_refresh >= QR_REFRESH_MIN_INTERVAL_S:
        status = refresh_qr(api, status)
        state["last_qr_refresh_ts"] = now
        if status.get("qrcodeurl"):
            state["qr_refresh_fail_count"] = 0
        else:
            state["qr_refresh_fail_count"] = fail_count + 1
            log(f"qr_refresh_no_url: fail_count={state['qr_refresh_fail_count']}/{QR_REFRESH_MAX_FAILS}")
        now = time.time()

    QR_DIR.mkdir(parents=True, exist_ok=True)
    qr_ok = False
    if _fresh_qr(now):
        try:
            shutil.copy2(QR_SRC, QR_DST)
            os.chmod(QR_DST, 0o644)
            qr_ok = True
        except Exception as e:
            log(f"qr_copy_err {type(e).__name__}")
    status = {**status, "checked_at": now, "qr_file": str(QR_DST) if qr_ok else ""}
    try:
        STATUS_FILE.write_text(json.dumps(status, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass

    # 一次离线事件最多 2 封邮件：有码先发带码邮件；一直没码且刷新失败到阈值则补 1 封无码提醒。
    if not state.get("alerted_episode") and qr_ok:
        if send_alert_email(status, QR_DST):
            state["alerted_episode"] = True
            state["alert_had_qr"] = True
            state["alert_count"] = int(state.get("alert_count") or 0) + 1
            state["last_alert_ts"] = now
    elif (not state.get("alerted_episode")) and fail_count >= QR_REFRESH_MAX_FAILS and not qr_ok:
        if send_alert_email(status, None):
            state["alerted_episode"] = True
            state["alert_had_qr"] = False
            state["alert_count"] = int(state.get("alert_count") or 0) + 1
            state["last_alert_ts"] = now
    elif state.get("alerted_episode") and not state.get("alert_had_qr") and qr_ok:
        # 先前没码的提醒已经发过，后来刷出码了，补发一次带码的。
        if send_alert_email(status, QR_DST):
            state["alert_had_qr"] = True
            state["alert_count"] = int(state.get("alert_count") or 0) + 1
            state["last_alert_ts"] = now

    save_state(state)
    log("waiting_qrcode " + json.dumps({
        k: status.get(k) for k in ("loginPhase", "loginError", "qrcodeurl")
    }, ensure_ascii=False)[:260])
    return 0


if __name__ == "__main__":
    sys.exit(main())
