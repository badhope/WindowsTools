"""当前时间工具：用 IANA 时区返回本地日期、时间和星期。"""
from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

_WEEKDAYS = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")


def current_time(timezone: str = "Asia/Shanghai") -> dict:
    tz_name = (timezone or "Asia/Shanghai").strip()
    try:
        tz = ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, ValueError):
        return {"ok": False, "error": f"不认识的时区：{tz_name}。例子：Asia/Shanghai、Asia/Tokyo、UTC"}
    now = datetime.now(tz)
    return {
        "ok": True,
        "timezone": tz_name,
        "date": now.strftime("%Y-%m-%d"),
        "time": now.strftime("%H:%M:%S"),
        "weekday": _WEEKDAYS[now.weekday()],
        "iso": now.isoformat(timespec="seconds"),
        "human": f"{now.year}年{now.month}月{now.day}日 {_WEEKDAYS[now.weekday()]} {now.strftime('%H:%M')}",
    }
