"""匿名试用护栏（设计文档 §13 / §5.4）。

- 每设备每日 ≤ ANON_DEVICE_DAILY，每 IP 每日 ≤ ANON_IP_DAILY。
- 全局匿名每日 DeepSeek 调用 ≤ ANON_LLM_DAILY_BUDGET。
- Redis 为计数主源，缺失时降级为进程内计数（§13 降级），语义一致。
"""
from __future__ import annotations

import time
from datetime import date
from typing import Any

from app.core.config import get_settings
from app.core.errors import ApiError

_redis_client: Any = None
_redis_checked = False
_local: dict[str, int] = {}


def _get_redis() -> Any:
    global _redis_client, _redis_checked
    if _redis_checked:
        return _redis_client
    _redis_checked = True
    try:
        import redis as redis_lib

        _redis_client = redis_lib.Redis.from_url(get_settings().redis_url, socket_connect_timeout=1, decode_responses=True)
        _redis_client.ping()
    except Exception:
        _redis_client = None
    return _redis_client


def _day() -> str:
    return date.today().isoformat()


def _ttl_to_eod() -> int:
    now = time.time()
    from datetime import datetime, timedelta, timezone

    tomorrow = (datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)).timestamp()
    return max(1, int(tomorrow - now))


def _incr(key: str) -> int:
    r = _get_redis()
    if r is not None:
        try:
            val = r.incr(key)
            if val == 1:
                r.expire(key, _ttl_to_eod())
            return int(val)
        except Exception:
            pass
    _local[key] = _local.get(key, 0) + 1
    return _local[key]


def anon_device_used(device_id: str) -> int:
    return _incr(f"anon:dev:{device_id}:{_day()}")


def anon_ip_used(ip: str) -> int:
    return _incr(f"anon:ip:{ip}:{_day()}")


def anon_llm_used() -> int:
    return _incr(f"anon:llm:{_day()}")


def check_anon_quota(device_id: str, ip: str) -> None:
    """超限抛业务错误；登录用户不受影响。"""
    s = get_settings()
    if not s.anon_enabled:
        raise ApiError("ANON_QUOTA_EXCEEDED", "匿名试用当前未开放")
    if anon_device_used(device_id) > s.anon_device_daily:
        raise ApiError("ANON_QUOTA_EXCEEDED", "今日匿名生成次数已达上限，请登录后使用")
    if anon_ip_used(ip) > s.anon_ip_daily:
        raise ApiError("ANON_QUOTA_EXCEEDED", "当前网络匿名生成次数已达上限，请登录后使用")
    if anon_llm_used() > s.anon_llm_daily_budget:
        raise ApiError("ANON_BUDGET_EXHAUSTED", "匿名通道今日额度已用完，请登录后使用")


def reset_local_counters() -> None:
    """测试用：清空进程内计数。"""
    _local.clear()
    global _redis_checked
    _redis_checked = False
