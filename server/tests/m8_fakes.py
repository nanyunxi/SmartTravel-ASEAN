"""M8 单测共用的桩，不依赖真实 PG / Redis。

- FakeSession：最小 Session 桩，覆盖 auth / share / 会话路由用到的 query().filter().first()、add、flush、get。
- FakeRedis：带 TTL 的内存 Redis（INCRBY / EXPIRE / GET），时间取注入的时钟。
- ControllableClock：可冻结、可拨动的"现在"，monkeypatch 到 app.core.clock.now。
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from typing import Any

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

CST = timezone(timedelta(hours=8), name="Asia/Shanghai")


class _Query:
    def __init__(self, rows: list) -> None:
        self._rows = rows

    def filter(self, *criteria) -> "_Query":
        rows = self._rows
        for c in criteria:
            column, value = c.left.key, c.right.value
            rows = [r for r in rows if str(getattr(r, column, "")).lower() == str(value).lower()]
        return _Query(rows)

    def first(self):
        return self._rows[0] if self._rows else None


class FakeSession:
    def __init__(self, *rows) -> None:
        self.rows = list(rows)
        self.added: list = []
        self.flushed = 0
        self.committed = 0
        # rollback 时恢复到这里保存的快照（模拟真实事务语义：
        # flush 只写事务，commit 才落库，rollback 丢弃事务内改动）
        self._snapshot: dict[int, Any] = {}
        self._next_id = 1000

    def query(self, model) -> _Query:
        return _Query([r for r in self.rows if type(r) is model])

    def add(self, obj) -> None:
        self.added.append(obj)
        self.rows.append(obj)

    def flush(self) -> None:
        self.flushed += 1
        for r in self.rows:
            if getattr(r, "id", None) is None:
                self._next_id += 1
                r.id = self._next_id

    def commit(self) -> None:
        """提交：把当前值固化为新快照（之后 rollback 不会回退到这里之前）。"""
        self.committed += 1
        self._snapshot = {id(r): getattr(r, "refresh_jti", None) for r in self.rows}

    def rollback(self) -> None:
        """回滚：恢复到最后一次 commit 的快照（未 commit 的改动被丢弃）。"""
        for r in self.rows:
            if id(r) in self._snapshot:
                r.refresh_jti = self._snapshot[id(r)]

    def get(self, model, pk):
        return next((r for r in self.rows if type(r) is model and r.id == pk), None)


class FakeRedis:
    """带 TTL 的内存 Redis。`expires` 缺失表示没有 TTL（用于模拟 INCR 与 EXPIRE 之间崩溃）。"""

    def __init__(self, now) -> None:
        self.now = now
        self.data: dict[str, int] = {}
        self.expires: dict[str, float] = {}
        self.calls: list[str] = []

    def _alive(self, key: str) -> bool:
        if key in self.data and key in self.expires and self.expires[key] <= self.now().timestamp():
            del self.data[key]
            del self.expires[key]
        return key in self.data

    def ping(self) -> bool:
        return True

    def incrby(self, key: str, amount: int = 1) -> int:
        self.calls.append("incrby")
        if not self._alive(key):
            self.data[key] = 0
        self.data[key] += amount
        return self.data[key]

    def incr(self, key: str) -> int:
        """真实 Redis 同时有 INCR 与 INCRBY；两个都实现，旧代码才不会因桩缺方法而静默降级。"""
        return self.incrby(key, 1)

    def expire(self, key: str, seconds: int) -> bool:
        self.calls.append("expire")
        if not self._alive(key):
            return False
        self.expires[key] = self.now().timestamp() + seconds
        return True

    def get(self, key: str):
        return self.data[key] if self._alive(key) else None


class ControllableClock:
    """`__call__` 返回当前冻结时刻；set / advance 拨动它。

    可以用任意时区设置时刻（模拟"某一瞬间"）；返回时统一换算到项目时区，
    与真实的 clock.now() 契约一致（总是返回 Asia/Shanghai 的 aware 时间）。
    """

    def __init__(self, at: datetime) -> None:
        self.current = at

    def __call__(self) -> datetime:
        return self.current.astimezone(CST)

    def set(self, at: datetime) -> None:
        self.current = at

    def advance(self, **delta) -> None:
        self.current = self.current + timedelta(**delta)
