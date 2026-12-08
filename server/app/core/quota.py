"""匿名试用护栏（设计文档 §13 / §5.4）。

- 每设备每日 ≤ ANON_DEVICE_DAILY，每 IP 每日 ≤ ANON_IP_DAILY。
- 全局匿名每日 DeepSeek 调用 ≤ ANON_LLM_DAILY_BUDGET。
- Redis 为计数主源，缺失时降级为进程内计数（§13 降级），语义一致。
- "每日"统一按项目时区（app/core/clock.py）：日键与 Redis TTL 同一口径，
  键过期即换日，不存在"键已过期但日键未变"导致的提前重置。

`daily_incr` 是所有每日计数的公共入口（高德日预算见 integrations/amap.py）。
"""
from __future__ import annotations

import threading
import time
from typing import Any

from app.core import clock
from app.core.config import get_settings
from app.core.errors import ApiError

# Redis 连接失败后的重试间隔（秒）。失败不缓存到进程结束：多 worker 下若永久缓存失败，
# 先启动的 worker 会一直走进程内计数、后启动的走 Redis，共享预算会被放大。
REDIS_RETRY_SECONDS = 30.0

_redis_client: Any = None
_redis_checked = False          # 仅在连接成功后置 True
_redis_retry_at = 0.0           # 连接失败后的退避重试时间点（monotonic）
_local: dict[str, int] = {}     # 降级期间的进程内计数（键同 Redis 键，含日期）
_local_day: str | None = None
_local_lock = threading.Lock()


def _get_redis() -> Any:
    global _redis_client, _redis_checked, _redis_retry_at
    if _redis_checked:
        return _redis_client
    now = time.monotonic()
    if now < _redis_retry_at:
        return None
    try:
        import redis as redis_lib

        client = redis_lib.Redis.from_url(get_settings().redis_url, socket_connect_timeout=1, decode_responses=True)
        client.ping()
        _redis_client, _redis_checked = client, True
        return _redis_client
    except Exception:
        _redis_client = None
        _redis_retry_at = time.monotonic() + REDIS_RETRY_SECONDS
        return None


def daily_incr(key: str, amount: int = 1) -> int:
    """日计数器 `key` 增加 `amount`（传 0 即只读），返回累计值。

    Redis 可用：把降级期间攒下的进程内计数一并回灌后 INCRBY，并续期到项目时区下一个零点。
    Redis 不可用：进程内计数，换日清空。
    """
    global _local_day
    day = clock.today_iso()
    with _local_lock:
        if _local_day != day:
            _local.clear()  # 换日滚动：昨日键不再增长，也不会无限堆积
            _local_day = day
        pending = _local.pop(key, 0)
    r = _get_redis()
    if r is not None:
        try:
            val = int(r.incrby(key, amount + pending))
            # 每次都续期：INCR 与 EXPIRE 之间进程崩溃留下的无 TTL 键会在下次写入时自愈
            r.expire(key, clock.seconds_to_next_day())
            return val
        except Exception:
            pass
    with _local_lock:
        _local[key] = _local.get(key, 0) + amount + pending
        return _local[key]


def anon_device_used(device_id: str) -> int:
    return daily_incr(f"anon:dev:{device_id}:{clock.today_iso()}")


def anon_ip_used(ip: str) -> int:
    return daily_incr(f"anon:ip:{ip}:{clock.today_iso()}")


def anon_llm_used() -> int:
    return daily_incr(f"anon:llm:{clock.today_iso()}")


def check_anon_quota(device_id: str, ip: str) -> None:
    """超限抛业务错误；登录用户不受影响。"""
    s = get_settings()
    if not s.anon_enabled:
        raise ApiError("ANON_QUOTA_EXCEEDED", "匿名试用当前未开放")
    if anon_device_used(device_id) > s.anon_device_daily:
        raise ApiError("ANON_QUOTA_EXCEEDED", "今日匿名生成次数已达上限，请登录后使用")
    if anon_ip_used(ip) > s.anon_ip_daily:
        raise ApiError("ANON_QUOTA_EXCEEDED", "当前网络匿名生成次数已达上限，请登录后使用")
    # 注意（FIX-08）：全局匿名 LLM 预算不在这里判断。
    # 原实现按"每条游客消息"递增 anon_llm_used，纯规则轮次也计数，且 chat 与
    # /itineraries/anonymous 同链路会双重计数。现改为在真实 LLM 调用点
    # （app/llm/agent.py）计数与预检，语义为"全局匿名每日 DeepSeek 调用 ≤ 预算"。


def reset_local_counters() -> None:
    """测试用：清空进程内计数并重置 Redis 探测状态。"""
    global _redis_checked, _redis_retry_at, _redis_client, _local_day
    with _local_lock:
        _local.clear()
        _local_day = None
    _redis_checked = False
    _redis_retry_at = 0.0
    _redis_client = None
