"""QQ 群名片同步：通过 aiocqhttp 适配器的平台 API 批量设置机器人群名片。

不重启 NapCat、不修改 onebot11 配置；只调用适配器已声明的 get_login_info /
get_group_list / set_group_card。供插件启动时自动同步一次，也可由管理员
`/actions sync-cards [名字]` 手动重跑（例如新加群后）。
"""
from __future__ import annotations

import typing


def pick_qq_bot(bots: list[dict] | None, preferred: str = "") -> str:
    """从 get_bots() 的字典列表里挑出 aiocqhttp 适配器的机器人 UUID。"""
    items = [b for b in (bots or []) if isinstance(b, dict)]
    if preferred:
        for b in items:
            if str(b.get("uuid", "")) == str(preferred) and b.get("adapter") == "aiocqhttp":
                return str(preferred)
    for b in items:
        if b.get("adapter") == "aiocqhttp" and b.get("enable", True):
            return str(b.get("uuid", ""))
    for b in items:
        if b.get("adapter") == "aiocqhttp":
            return str(b.get("uuid", ""))
    return ""


def normalize_group_ids(raw: typing.Any) -> list[str]:
    """兼容 list / {"groups":[...]} / {"data":[...]} / UserGroup 对象三种返回形态，返回去重后的群号列表。"""
    if isinstance(raw, dict):
        items = raw.get("groups") or raw.get("data") or []
    elif isinstance(raw, (list, tuple)):
        items = raw
    elif callable(getattr(raw, "model_dump", None)):
        return normalize_group_ids(raw.model_dump())
    else:
        obj_items = getattr(raw, "groups", None) or getattr(raw, "data", None) or []
        items = obj_items if isinstance(obj_items, (list, tuple)) else []
    out: list[str] = []
    for item in items:
        if isinstance(item, dict):
            gid = item.get("id") or item.get("group_id") or item.get("group") or ""
        else:
            gid = getattr(item, "id", None) or getattr(item, "group_id", "") or ""
        gid = str(gid).strip()
        if gid and gid not in out:
            out.append(gid)
    return out


def extract_login_user_id(raw: typing.Any) -> str:
    """从 get_login_info 返回里取 user_id，兼容包在 data 里的 OneBot 响应。"""
    cur = raw
    for _ in range(3):
        if isinstance(cur, dict):
            if "user_id" in cur and cur.get("user_id") not in (None, ""):
                return str(cur.get("user_id"))
            cur = cur.get("data")
        else:
            break
    return ""


def response_ok(raw: typing.Any) -> tuple[bool, str]:
    """判断 OneBot/适配器返回是否成功；retcode 非 0、status=failed 或 error 非空视为失败。"""
    if raw is None:
        return True, ""
    if isinstance(raw, dict):
        if raw.get("error"):
            return False, str(raw.get("error"))[:160]
        if "retcode" in raw and raw.get("retcode") not in (0, "0", None):
            return False, f"retcode={raw.get('retcode')}"
        if str(raw.get("status", "")).lower() in ("failed", "fail", "error"):
            return False, str(raw.get("message") or raw.get("wording") or "status=failed")[:160]
    return True, ""


async def sync_group_cards(call_platform_api, bots: list[dict] | None, card_name: str,
                           preferred_bot: str = "") -> dict:
    """给所有群设置机器人群名片。

    call_platform_api 签名：async (bot_uuid, action, params) -> Any。
    返回 {"card","total","ok","failed","failures":[...]}，不打印 token 或配置。
    """
    card = str(card_name or "").strip() or "大嘴鱼"
    qq_uuid = pick_qq_bot(bots, preferred_bot)
    if not qq_uuid:
        raise RuntimeError("没有找到启用中的 aiocqhttp 机器人")

    login_raw = await call_platform_api(
        qq_uuid, "call_platform_api", {"action": "get_login_info", "params": {}}
    )
    user_id = extract_login_user_id(login_raw)
    if not user_id:
        raise RuntimeError("get_login_info 未返回 user_id")

    groups_raw = await call_platform_api(qq_uuid, "get_group_list", {})
    group_ids = normalize_group_ids(groups_raw)
    result: dict[str, typing.Any] = {
        "card": card,
        "total": len(group_ids),
        "ok": 0,
        "failed": 0,
        "failures": [],
    }
    uid_value = int(user_id) if user_id.isdigit() else user_id
    for gid in group_ids:
        gid_value = int(gid) if gid.isdigit() else gid
        try:
            raw = await call_platform_api(
                qq_uuid,
                "call_platform_api",
                {
                    "action": "set_group_card",
                    "params": {"group_id": gid_value, "user_id": uid_value, "card": card},
                },
            )
            ok, err = response_ok(raw)
        except Exception as e:  # 单个群失败不影响其他群
            ok, err = False, str(e)[:160]
        if ok:
            result["ok"] += 1
        else:
            result["failed"] += 1
            failure: dict[str, typing.Any] = {"group_id": gid, "error": err}
            # 附带机器人在该群的身份/现名片，便于区分“群主不能改名片”“管理员限制”等原因。
            try:
                probe = await call_platform_api(
                    qq_uuid,
                    "call_platform_api",
                    {
                        "action": "get_group_member_info",
                        "params": {"group_id": gid_value, "user_id": uid_value, "no_cache": True},
                    },
                )
                info = None
                if isinstance(probe, dict):
                    # 旧适配器直接返回成员字段；新接口可能包在 data 里。
                    for cand in (probe, probe.get("data")):
                        if isinstance(cand, dict) and any(k in cand for k in ("role", "card", "nickname")):
                            info = cand
                            break
                if isinstance(info, dict):
                    for key in ("role", "card", "nickname"):
                        if info.get(key) not in (None, ""):
                            failure[key] = str(info.get(key))[:80]
            except Exception:
                pass
            result["failures"].append(failure)
    return result


def format_sync_result(res: dict) -> str:
    text = (
        f"群名片同步：{res.get('card', '大嘴鱼')}，"
        f"共 {res.get('total', 0)} 个群，成功 {res.get('ok', 0)}，失败 {res.get('failed', 0)}。"
    )
    failures = res.get("failures") or []
    if failures:
        def _one(f: dict) -> str:
            detail = str(f.get("error", "失败"))
            extras = []
            if f.get("role"):
                extras.append(f"身份 {f.get('role')}")
            if f.get("card"):
                extras.append(f"现名片 {f.get('card')}")
            if extras:
                detail += "；" + "，".join(extras)
            return f"{f.get('group_id')}（{detail}）"

        preview = "；".join(_one(f) for f in failures[:5])
        text += f"\n失败明细：{preview}"
        if len(failures) > 5:
            text += f" 等 {len(failures)} 个"
    return text