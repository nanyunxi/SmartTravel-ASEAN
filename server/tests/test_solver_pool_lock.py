"""求解池与互斥锁回归（2026-12-20 修真实死锁）。

**真实缺陷**：连续调用 `solve_payload` 全部返回 `RATE_LIMITED`（"求解通道繁忙"），
导致 `replan` 永远 `NO_FIT`、用户无法调整行程。

两个叠加原因
------------
1. **锁残留**：`_RedisLock` 用 `SET NX EX 10` 抢锁，持锁进程异常退出时
   `finally` 不执行 → 锁残留最长 10 秒，期间所有求解都被拒。
   进程内兜底还是个**永不超时的布尔量**（`self._local`），一旦卡住永久失效。

2. **进程池 bootstrap 崩溃**：Windows 用 `spawn`，子进程会重新导入主模块；
   若进程池在导入期创建会抛
   `RuntimeError: An attempt has been made to start a new process before...`
   原实现没有捕获，整个求解链路在 Windows 上不可用。

修法
----
- 锁值带**持有者标识**（pid-线程-随机），释放只删自己的；同 pid 残留可接管；
- 进程内兜底改为**带 TTL 的时间戳**，不再是永久布尔量；
- 进程池创建失败 → 返回 None，`solve_queued` 降级为**本进程直解**
  （`solve_isolated` 只依赖纯数据，正确性等价）。
"""
from __future__ import annotations

import os
import time

os.environ.setdefault("APP_SECRET", "test-secret-32-bytes-long-enough")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

from app.solver import pool as pool_mod  # noqa: E402
from app.solver.pool import LOCK_TTL_S, SolveBusy, _RedisLock  # noqa: E402

_MIN_PAYLOAD = {
    "request": {"days": 1, "start_date": "2026-12-20",
                "start_time": "09:00", "rhythm": "relaxed"},
    "pois": [{
        "id": 9, "name_zh": "独秀峰", "lat": 25.28, "lng": 110.30,
        "stay_minutes": 90, "walk_intensity": 2, "ticket_cny": 0.0,
        "category": "scenic", "city": "桂林市",
        "open_min": 480, "close_min": 1080, "entry_cutoff_min": 1050,
    }],
    "matrix": {},
}


# ---------------- 锁：TTL 与持有者 ----------------

def test_lock_ttl_constant() -> None:
    """锁 TTL 必须与 §6.3 一致（10 秒）。"""
    assert LOCK_TTL_S == 10


def test_lock_has_holder_token() -> None:
    """锁值必须带持有者标识，否则无法区分"自己的锁"与"别人的锁"。"""
    lk = _RedisLock()
    assert hasattr(lk, "_token")
    assert str(os.getpid()) in lk._token


def test_lock_local_fallback_has_ttl() -> None:
    """进程内兜底必须是**带 TTL 的时间戳**，不能是永久布尔量。

    原实现 `self._local: bool` 一旦卡住永久失效（实测连续 5 次 RATE_LIMITED）。
    """
    lk = _RedisLock()
    assert hasattr(lk, "_local_until"), "应有 _local_until 时间戳"
    assert isinstance(lk._local_until, float)
    assert not hasattr(lk, "_local"), "旧的永久布尔量应已移除"


def test_local_fallback_expires() -> None:
    """进程内兜底过期后应能重新获取。"""
    lk = _RedisLock()
    lk._redis = None          # 强制走进程内分支
    assert lk.acquire() is True
    assert lk.acquire() is False, "未释放前应拒绝"
    # 模拟时间流逝到 TTL 之后
    lk._local_until = time.monotonic() - 1
    assert lk.acquire() is True, "TTL 过期后应可重新获取"


def test_local_fallback_release_resets() -> None:
    lk = _RedisLock()
    lk._redis = None
    lk.acquire()
    lk.release()
    assert lk._local_until == 0.0


# ---------------- 进程池降级 ----------------

def test_get_pool_survives_creation_failure(monkeypatch) -> None:
    """进程池创建失败不能抛异常，必须返回 None 让调用方降级。"""
    def _boom(*a, **k):
        raise RuntimeError("spawn bootstrap failed")

    monkeypatch.setattr(pool_mod, "_pool", None)
    monkeypatch.setattr(pool_mod, "ProcessPoolExecutor", _boom)
    assert pool_mod._get_pool() is None


def test_solve_queued_falls_back_to_direct(monkeypatch) -> None:
    """进程池不可用时，`solve_queued` 必须**本进程直解**而不是抛错。"""
    monkeypatch.setattr(pool_mod, "_pool", None)
    monkeypatch.setattr(pool_mod, "_get_pool", lambda: None)
    monkeypatch.setattr(pool_mod, "solve_isolated",
                        lambda p: {"feasible": True, "reason": "", "plan": {}, "stats": {}})
    lk = _RedisLock()
    lk._redis = None
    monkeypatch.setattr(pool_mod, "_RedisLock", lambda: lk)
    out = pool_mod.solve_queued(_MIN_PAYLOAD)
    assert out["feasible"] is True


def test_solve_queued_falls_back_on_runtime_error(monkeypatch) -> None:
    """进程池 submit 抛 RuntimeError（spawn 场景）也要降级直解。"""
    class _BadPool:
        def submit(self, *a, **k):
            raise RuntimeError("An attempt has been made to start a new process")

    monkeypatch.setattr(pool_mod, "_get_pool", lambda: _BadPool())
    monkeypatch.setattr(pool_mod, "solve_isolated",
                        lambda p: {"feasible": True, "reason": "", "plan": {}, "stats": {}})
    lk = _RedisLock()
    lk._redis = None
    monkeypatch.setattr(pool_mod, "_RedisLock", lambda: lk)
    out = pool_mod.solve_queued(_MIN_PAYLOAD)
    assert out["feasible"] is True


def test_solve_queued_raises_busy_when_locked(monkeypatch) -> None:
    """锁被占时必须抛 SolveBusy（转 429），不能静默绕过互斥。"""
    class _Held:
        def acquire(self):
            return False

        def release(self):
            pass

    monkeypatch.setattr(pool_mod, "_RedisLock", lambda: _Held())
    try:
        pool_mod.solve_queued(_MIN_PAYLOAD)
    except SolveBusy:
        return
    raise AssertionError("锁被占时应抛 SolveBusy")


def test_lock_released_after_failure(monkeypatch) -> None:
    """求解失败后锁必须释放，否则后续请求全被拒。"""
    lk = _RedisLock()
    lk._redis = None
    monkeypatch.setattr(pool_mod, "_RedisLock", lambda: lk)
    monkeypatch.setattr(pool_mod, "_get_pool", lambda: None)

    def _raise(p):
        raise ValueError("boom")

    monkeypatch.setattr(pool_mod, "solve_isolated", _raise)
    try:
        pool_mod.solve_queued(_MIN_PAYLOAD)
    except ValueError:
        pass
    assert lk._local_until == 0.0, "失败后锁必须已释放"
