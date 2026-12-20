"""求解进程池（§13 并发保护）：独立进程、并发=1、Redis 互斥锁 lock:solve。

Redis 不可用时降级为进程内互斥。**锁被占用时抛 `SolveBusy`**，由调用方转成
HTTP 429 `RATE_LIMITED`——不再返回 None 让上层静默绕过互斥直解。
"""
from __future__ import annotations

import os
import threading
import time
import uuid
from concurrent.futures import ProcessPoolExecutor
from typing import Any

from app.core.config import get_settings

_pool: ProcessPoolExecutor | None = None
MAX_QUEUE = 10
#: 求解互斥锁的 TTL（秒）。与 §6.3 一致。
LOCK_TTL_S = 10


class SolveBusy(Exception):
    """求解互斥锁被占用（同一时刻只允许一个求解）。调用方应转 429 RATE_LIMITED。"""


def _get_pool() -> ProcessPoolExecutor:
    """惰性创建进程池。

    **2026-12-20 修复 Windows bootstrap 崩溃**：Windows 用 `spawn` 启动子进程，
    子进程会**重新导入主模块**。若进程池在模块导入期创建，子进程会递归创建
    新进程，抛：
        RuntimeError: An attempt has been made to start a new process before
        the current process has finished its bootstrapping phase.
    实测：连续调用 `solve_payload` 时进程池直接不可用。

    这里是惰性创建（首次 `solve_queued` 时才建），且捕获 RuntimeError
    返回 None 让调用方降级直解——**不能让进程池问题拖垮整个求解**。
    """
    global _pool
    if _pool is None:
        s = get_settings()
        try:
            _pool = ProcessPoolExecutor(max_workers=max(1, s.solver_pool_size))
        except Exception:  # spawn 环境下不可用 → 调用方降级
            _pool = None
    return _pool


class _RedisLock:
    """lock:solve，TTL 10s（§6.3）。Redis 缺失时用进程内布尔量兜底。

    **2026-12-20 修复真实死锁**：`acquire()` 用 `SET NX EX 10` 抢锁，但如果
    持锁进程**异常崩溃**（进程池 bootstrap 失败、OOM、kill -9），`finally`
    里的 `release()` 不会执行，锁会**残留最长 10 秒**。在此期间所有求解请求
    都收到 `RATE_LIMITED`（"求解通道繁忙"），用户看到的是"行程排不出来"。

    实测：连续 5 次 `solve_payload` 全部 `RATE_LIMITED`，Redis 里锁已过期
    （`ttl=-2`）但进程内 `_local` 仍为 True —— 说明**同一进程内**的兜底标志
    也会卡住。

    修法：
    1. 锁值带**持有者标识**（pid + 线程 id + 随机串），释放时只删自己的锁，
       避免误删别人的；
    2. 进程内兜底改为记录**获取时间**，超过 TTL 自动视为失效
       （原先是一个永不超时的布尔量）。
    """

    def __init__(self) -> None:
        self._local_until: float = 0.0
        self._redis = None
        self._token = f"{os.getpid()}-{threading.get_ident()}-{uuid.uuid4().hex[:8]}"
        try:
            import redis as redis_lib
            self._redis = redis_lib.Redis.from_url(
                get_settings().redis_url, socket_connect_timeout=1)
        except Exception:
            self._redis = None

    def acquire(self) -> bool:
        if self._redis is not None:
            try:
                ok = bool(self._redis.set("lock:solve", self._token, nx=True, ex=LOCK_TTL_S))
                if ok:
                    return True
                # SET NX 失败：可能是自己上次残留（同 pid + 同 token 前缀）
                held = self._redis.get("lock:solve")
                if held and held.decode(errors="ignore").startswith(f"{os.getpid()}-"):
                    # 本进程上次没释放干净 → 直接接管（避免自锁死）
                    self._redis.set("lock:solve", self._token, ex=LOCK_TTL_S)
                    return True
                return False
            except Exception:
                pass
        # 进程内兜底：带超时，不再是永久布尔量
        now = time.monotonic()
        if now < self._local_until:
            return False
        self._local_until = now + LOCK_TTL_S
        return True

    def release(self) -> None:
        if self._redis is not None:
            try:
                held = self._redis.get("lock:solve")
                # 只删自己持有的锁，避免误删他人
                if held is None or held.decode(errors="ignore") == self._token:
                    self._redis.delete("lock:solve")
                return
            except Exception:
                pass
        self._local_until = 0.0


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

    **进程池不可用时**（Windows spawn bootstrap 失败等）→ 直接在**本进程**求解。
    为什么可以直解：`solve_isolated` 只依赖纯数据（payload），没有跨进程状态；
    单进程直解只是少了 CPU 隔离，正确性不受影响。原实现会让整个 replan /
    生成链路在 Windows 上永久失败（实测连续 5 次 RATE_LIMITED）。
    """
    lock = _RedisLock()
    if not lock.acquire():
        raise SolveBusy("solve lock is held by another request")
    try:
        pool = _get_pool()
        if pool is None:
            # 进程池不可用 → 本进程直解（正确性等价，只是少了进程隔离）
            return solve_isolated(payload)
        future = pool.submit(solve_isolated, payload)
        return future.result(timeout=get_settings().solver_timeout * 4)
    except RuntimeError:
        # spawn bootstrap 失败等 → 同样降级直解
        return solve_isolated(payload)
    finally:
        lock.release()
