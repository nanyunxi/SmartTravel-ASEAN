"""登录用户 / 游客突发限流（FIX-08，框架铁律 6）。

匿名已有三层日配额护栏（core/quota.py），但登录用户 chat 接口零限流零预算——
脚本可无限消耗 DeepSeek 费用与求解资源。本模块补固定窗口限流。

- Redis INCR + EXPIRE 固定窗口（复用 quota 的探测与降级模式）；
- Redis 不可用 → 进程内计数（同 quota 语义）；
- 超限抛 ApiError("RATE_LIMITED")（已在 ERROR_CATALOG，HTTP 429）。
"""
from __future__ import annotations

import threading
import time
from typing import Any

from app.core import quota as _quota
from app.core.errors import ApiError

# 降级期间的进程内窗口计数：key -> (窗口起点 monotonic, 计数)
_local: dict[str, tuple[float, int]] = {}
_local_lock = threading.Lock()


def check_rate_limit(key: str, limit: int, window_s: int) -> None:
    """固定窗口限流：同一 key 在 window_s 秒内超过 limit 次即抛 429。

    传 limit<=0 表示不限制（便于配置项关闭）。
    """
    if limit <= 0 or window_s <= 0:
        return
    count = _incr(key, window_s)
    if count > limit:
        raise ApiError("RATE_LIMITED", "请求过于频繁，请稍后重试")


def _incr(key: str, window_s: int) -> int:
    """窗口计数 +1，返回当前窗口内计数。"""
    r = _quota._get_redis()
    if r is not None:
        try:
            val = int(r.incr(key))
            if val == 1:
                # 首次写入才设过期，避免每次刷新 TTL 导致窗口永不过期
                r.expire(key, window_s)
            return val
        except Exception:
            pass
    # 进程内降级
    now = time.monotonic()
    with _local_lock:
        start, n = _local.get(key, (now, 0))
        if now - start >= window_s:
            start, n = now, 0
        n += 1
        _local[key] = (start, n)
        return n


def user_key(user_id: int, window: str) -> str:
    """登录用户限流键：rl:user:{id}:{window}。"""
    return f"rl:user:{user_id}:{window}"


def guest_key(device_id: str, window: str) -> str:
    return f"rl:guest:{device_id}:{window}"


def ip_key(ip: str, window: str) -> str:
    return f"rl:ip:{ip}:{window}"


def reset_local() -> None:
    """测试用：清空进程内窗口计数。"""
    with _local_lock:
        _local.clear()
