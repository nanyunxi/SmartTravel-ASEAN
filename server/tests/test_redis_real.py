"""真实 Redis 路径回归（有 Redis 时执行，无则跳过）。

test_fix06_kv.py 的 fixture 强制 `kv._client -> None`，因此它只覆盖降级路径；
真实 Redis 分支（ZSET 补发、NX 幂等、TTL）此前从未被测试执行过。
本文件补上这一段：不 monkeypatch，直接用 REDIS_URL 连真库。

前置（PowerShell）：
    $env:REDIS_URL = "redis://localhost:6379/0"
    python -m pytest tests/test_redis_real.py -v
"""
from __future__ import annotations

import os
import uuid

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import pytest

from app.core import kv


def _redis_available() -> bool:
    try:
        import redis

        r = redis.Redis.from_url(os.environ["REDIS_URL"], socket_connect_timeout=2)
        return bool(r.ping())
    except Exception:
        return False


REDIS_REQUIRED = pytest.mark.skipif(not _redis_available(), reason="本机无可用 Redis")


@pytest.fixture()
def real_redis():
    assert kv.available(), "fixture 要求真实 Redis 可用"
    yield kv
    kv.reset_local()


def _uniq() -> str:
    return f"test:{uuid.uuid4().hex[:12]}"


@REDIS_REQUIRED
def test_redis_is_actually_used(real_redis) -> None:
    """确认 kv 真的连上了 Redis，而不是静默降级。"""
    assert kv.available() is True


@REDIS_REQUIRED
def test_real_set_get_delete(real_redis) -> None:
    k = _uniq()
    assert kv.get(k) is None
    assert kv.set_ex(k, {"a": 1, "b": [2, 3]}, 60) is True
    assert kv.get(k) == {"a": 1, "b": [2, 3]}
    kv.delete(k)
    assert kv.get(k) is None


@REDIS_REQUIRED
def test_real_nx_only_first_write(real_redis) -> None:
    """SET NX：只有第一次写入成功（幂等去重的基础）。"""
    k = _uniq()
    assert kv.set_ex(k, {"v": 1}, 60, nx=True) is True
    assert kv.set_ex(k, {"v": 2}, 60, nx=True) is False
    assert kv.get(k) == {"v": 1}
    kv.delete(k)


@REDIS_REQUIRED
def test_real_stream_log_zset_replay(real_redis) -> None:
    """SSE 补发：ZSET 按 seq 有序，replay 只返回 last_event_id 之后的事件。"""
    key = _uniq()
    try:
        for i in range(1, 6):
            kv.zadd(key, {float(i): {"event": "e", "data": {"i": i}, "seq": i}})

        got = kv.zrangebyscore(key, 3.5, float("inf"))
        assert len(got) == 2
        assert [g["seq"] for g in got] == [4, 5]

        # 移除 4 以下的，只留 4、5
        kv.zremrangebyscore(key, 0, 3)
        assert [g["seq"] for g in kv.zrangebyscore(key, 0, float("inf"))] == [4, 5]
    finally:
        kv.delete(key)


@REDIS_REQUIRED
def test_real_ttl_expires(real_redis) -> None:
    """TTL 生效：写入 1 秒后键消失（真实 Redis 的过期语义）。"""
    import time

    k = _uniq()
    kv.set_ex(k, {"x": 1}, 1)
    assert kv.get(k) == {"x": 1}
    time.sleep(1.5)
    assert kv.get(k) is None


@REDIS_REQUIRED
def test_real_expire_extends(real_redis) -> None:
    k = _uniq()
    kv.set_ex(k, {"x": 1}, 1)
    kv.expire(k, 60)
    import time

    time.sleep(1.5)
    assert kv.get(k) == {"x": 1}, "expire 应延长 TTL"
    kv.delete(k)
