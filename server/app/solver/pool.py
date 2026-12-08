"""求解进程池（§13 并发保护）：独立进程、并发=1、Redis 互斥锁 lock:solve。

Redis 不可用时降级为进程内互斥。**锁被占用时抛 `SolveBusy`**，由调用方转成
HTTP 429 `RATE_LIMITED`——不再返回 None 让上层静默绕过互斥直解。
"""
from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor
from typing import Any

from app.core.config import get_settings

_pool: ProcessPoolExecutor | None = None
MAX_QUEUE = 10


class SolveBusy(Exception):
    """求解互斥锁被占用（同一时刻只允许一个求解）。调用方应转 429 RATE_LIMITED。"""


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


def solve_queued(payload: dict[str, Any]) -> dict[str, Any]:
    """带互斥的求解入口。

    锁被占用 → 抛 `SolveBusy`（调用方转 429 RATE_LIMITED）；
    池故障/超时 → 原样抛出，由调用方按部署档位决定是否降级直解。
    """
    lock = _RedisLock()
    if not lock.acquire():
        raise SolveBusy("solve lock is held by another request")
    try:
        future = _get_pool().submit(solve_isolated, payload)
        return future.result(timeout=get_settings().solver_timeout * 4)
    finally:
        lock.release()
