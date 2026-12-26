#!/usr/bin/env python3
"""BigRobot QQ 登录态看门狗（不改 QQ 登录态，只检测/刷新二维码/发邮件告警）。

与 ws_heal.py 的分工：
- ws_heal: QQ 已登录但 LangBot 的 OneBot WS 断开时，切换 NapCat WS 客户端配置重连。
- qq_watch: QQ 登录态失效（KickedOffLine / 等待扫码）时，保持最新二维码，
  并把二维码发到 QQ 邮箱；每 15 分钟最多一封，恢复在线后自动复位。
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
ALERT_INTERVAL_S = int(os.environ.get("QQ_ALERT_INTERVAL_S", "900"))
QR_MAX_AGE_S = int(os.environ.get("QQ_QR_MAX_AGE_S", "60"))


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
        STATE_FILE.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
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
    msg = EmailMessage()
    msg["Subject"] = "大嘴鱼 QQ 掉线了，扫码就能回来"
    msg["From"] = user
    msg["To"] = to
    body = (
        "大嘴鱼 QQ 登录态掉了（腾讯踢下线或登录失效）。\n\n"
        f"时间：{time.strftime('%Y-%m-%d %H:%M:%S')}\n"
        f"登录阶段：{status.get('loginPhase')}\n"
        f"登录错误：{status.get('loginError') or '无'}\n\n"
        "请用大嘴鱼 QQ（3876137118）扫邮件里的二维码（或打开下面的登录链接）。\n"
        "二维码约 2 分钟过期；过期后看门狗会继续刷新，下一封告警会带新码。\n\n"
        f"登录链接：{status.get('qrcodeurl') or ''}\n"
    )
    msg.set_content(body)
    if qr_path and qr_path.exists():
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
        log("alert_sent ok")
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
        state["last_alert_ts"] = 0
        state["alert_count"] = 0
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
        log("offline_detected " + json.dumps(status, ensure_ascii=False)[:300])

    # 尽量保持二维码新鲜：文件超龄或状态提示过期/为空时刷新
    src_age = None
    try:
        src_age = now - QR_SRC.stat().st_mtime
    except Exception:
        pass
    need_refresh = (not status.get("qrcodeurl")) or ("过期" in str(status.get("loginError") or ""))
    if need_refresh and now - float(state.get("last_qr_refresh_ts") or 0) >= 20:
        status = refresh_qr(api, status)
        state["last_qr_refresh_ts"] = now

    QR_DIR.mkdir(parents=True, exist_ok=True)
    qr_ok = False
    try:
        if QR_SRC.exists() and now - QR_SRC.stat().st_mtime < 600:
            shutil.copy2(QR_SRC, QR_DST)
            os.chmod(QR_DST, 0o644)
            qr_ok = True
    except Exception as e:
        log(f"qr_copy_err {type(e).__name__}")
    status = {**status, "checked_at": now, "qr_file": str(QR_DST) if qr_ok else ""}
    STATUS_FILE.write_text(json.dumps(status, ensure_ascii=False), encoding="utf-8")

    last_alert = float(state.get("last_alert_ts") or 0)
    alert_interval = ALERT_INTERVAL_S if int(state.get("alert_count") or 0) < 2 else max(ALERT_INTERVAL_S, 1800)
    if last_alert == 0 or (now - last_alert >= alert_interval):
        # 发信前强制刷新，确保邮件里的二维码是全新鲜、还能扫的
        try:
            qr_age = time.time() - QR_SRC.stat().st_mtime
        except Exception:
            qr_age = 9999
        if qr_age > 25:
            status = refresh_qr(api, status)
            state["last_qr_refresh_ts"] = time.time()
            now = time.time()
            try:
                if QR_SRC.exists():
                    shutil.copy2(QR_SRC, QR_DST); os.chmod(QR_DST, 0o644); qr_ok = True
            except Exception:
                pass
            status = {**status, "checked_at": now, "qr_file": str(QR_DST) if qr_ok else ""}
            STATUS_FILE.write_text(json.dumps(status, ensure_ascii=False), encoding="utf-8")
        ok = send_alert_email(status, QR_DST if qr_ok else None)
        if ok:
            state["last_alert_ts"] = now
            state["alert_count"] = int(state.get("alert_count") or 0) + 1
    save_state(state)
    log("waiting_qrcode " + json.dumps({k: status.get(k) for k in ("loginPhase", "loginError", "qrcodeurl")}, ensure_ascii=False)[:260])
    return 0


if __name__ == "__main__":
    sys.exit(main())
