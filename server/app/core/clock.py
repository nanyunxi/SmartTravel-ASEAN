"""项目时区口径：全项目的"今天 / 每日"统一按 Asia/Shanghai（桂林本地日）。

容器默认 UTC、开发机可能是任意时区，`date.today()` 与 `datetime.now(timezone.utc)` 混用会让
"每日配额"在换日时刻被提前重置、行程"今天"差一天。规则只有一条：凡是"日期"的业务语义都走这里；
纯时间戳（created_at / last_login_at / 日志）仍用 UTC，不受本模块影响。

- `today()` / `today_iso()`：项目日的"今天"。
- `seconds_to_next_day()`：到项目时区下一个零点的秒数。Redis 日键的 TTL 必须用它，
  这样"键过期"与"日键换日"发生在同一时刻。

Asia/Shanghai 无夏令时；运行环境缺 IANA tzdata 时退化为固定 UTC+8，两者结果一致。
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone, tzinfo

PROJECT_TZ_NAME = "Asia/Shanghai"
_FALLBACK_TZ = timezone(timedelta(hours=8), name=PROJECT_TZ_NAME)


def _load_tz() -> tzinfo:
    try:
        from zoneinfo import ZoneInfo

        return ZoneInfo(PROJECT_TZ_NAME)
    except Exception:  # ZoneInfoNotFoundError：镜像未装 tzdata
        return _FALLBACK_TZ


PROJECT_TZ: tzinfo = _load_tz()


def now() -> datetime:
    """项目时区的当前时刻。测试可 monkeypatch 本函数固定"现在"。"""
    return datetime.now(PROJECT_TZ)


def today() -> date:
    # 显式换算到项目时区，不依赖 now() 返回值自带哪个时区
    return now().astimezone(PROJECT_TZ).date()


def today_iso() -> str:
    return today().isoformat()


def seconds_to_next_day(at: datetime | None = None) -> int:
    """`at` 到项目时区下一个零点的秒数（≥1）。`at` 可为任意时区的 aware 时间。"""
    local = (at or now()).astimezone(PROJECT_TZ)
    next_midnight = (local + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return max(1, int((next_midnight - local).total_seconds()))
