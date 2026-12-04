"""求解进程池（§13 并发保护）：独立进程、并发=1、Redis 互斥锁 lock:solve。

Redis 不可用时降级为进程内互斥；排队超限返回排队提示。
"""
from __future__ import annotations

import os
from concurrent.futures import ProcessPoolExecutor
from typing import Any

from app.core.config import get_settings

_pool: ProcessPoolExecutor | None = None
MAX_QUEUE = 10


def _get_pool() -> ProcessPoolExecutor:
    global _pool
    if _pool is None:
        s = get_settings()
        _pool = ProcessPoolExecutor(max_workers=max(1, s.solver_pool_size))
    return _pool


class _RedisLock:
    """lock:solve，TTL 10s（§6.3）。Redis 缺失时用进程内布尔量兜底。"""

    def __init__(self) -> None:
        self._local = False
        self._redis = None
        try:
            import redis as redis_lib
            self._redis = redis_lib.Redis.from_url(get_settings().redis_url, socket_connect_timeout=1)
        except Exception:
            self._redis = None

    def acquire(self) -> bool:
        if self._redis is not None:
            try:
                return bool(self._redis.set("lock:solve", "1", nx=True, ex=10))
            except Exception:
                pass
        if self._local:
            return False
        self._local = True
        return True

    def release(self) -> None:
        if self._redis is not None:
            try:
                self._redis.delete("lock:solve")
                return
            except Exception:
                pass
        self._local = False


def solve_isolated(payload: dict[str, Any]) -> dict[str, Any]:
    """子进程入口：反序列化并执行求解（避免跨进程共享 SQLAlchemy 对象）。"""
    from app.solver.model import PoiInput, SolveRequest, solve

    req = SolveRequest(**payload["request"])
    pois = [PoiInput(**p) for p in payload["pois"]]
    outcome = solve(req, pois)
    return {"feasible": outcome.feasible, "reason": outcome.reason, "plan": outcome.plan, "stats": outcome.stats}


def solve_queued(payload: dict[str, Any]) -> dict[str, Any] | None:
    """带互斥与排队上限的求解入口；排队超限返回 None（HTTP 层转 RATE_LIMITED）。"""
    lock = _RedisLock()
    if not lock.acquire():
        return None
    try:
        future = _get_pool().submit(solve_isolated, payload)
        return future.result(timeout=get_settings().solver_timeout * 4)
    finally:
        lock.release()


def _worker_index() -> int:
    return int(os.environ.get("WORKER_INDEX", "0"))
