"""轻量 KV 访问（FIX-06）：幂等缓存与 SSE 补发日志共用。

设计要点：
- **不引入新依赖**：复用 `core/quota.py` 的 Redis 探测模式（延迟连接 + 30s 退避 + 不可用降级），
  这里只做薄封装，不重复实现退避逻辑。
- **降级语义**：Redis 不可用时回退进程内实现（单 worker 下等价）。多 worker 前必须先确认
  Redis 可用（与 FIX-04 的单 worker 约定配套）。
- 序列化统一用 orjson（requirements 已含），与现有 SSE 输出结构一致。
"""
from __future__ import annotations

import threading
import time
from typing import Any

import orjson

from app.core import quota as _quota

# 降级存储：普通键 → (过期时间戳, 原始字节)；有序集合 → {key: {score: member_bytes}}
_local: dict[str, tuple[float, bytes]] = {}
_local_zset: dict[str, dict[float, bytes]] = {}
_local_lock = threading.Lock()


def _client() -> Any:
    """复用 quota 的 Redis 探测（同一套退避策略，避免两处各连一个连接池）。"""
    return _quota._get_redis()


def available() -> bool:
    """Redis 当前是否可用（调用方可据此选择降级路径）。"""
    return _client() is not None


def dumps(value: Any) -> bytes:
    return orjson.dumps(value)


def loads(raw: bytes | str) -> Any:
    if isinstance(raw, str):
        raw = raw.encode("utf-8")
    return orjson.loads(raw)


# ---------------- 普通键 ----------------

def set_ex(key: str, value: Any, ttl_s: int, *, nx: bool = False) -> bool:
    """写入并设置过期。`nx=True` 时仅在键不存在时写入，返回是否写入成功。"""
    raw = dumps(value)
    r = _client()
    if r is not None:
        try:
            if nx:
                return bool(r.set(key, raw, nx=True, ex=ttl_s))
            r.set(key, raw, ex=ttl_s)
            return True
        except Exception:
            pass
    with _local_lock:
        hit = _local.get(key)
        alive = hit is not None and time.time() <= hit[0]
        if nx and alive:
            return False
        _local[key] = (time.time() + ttl_s, raw)
        return True


def get(key: str) -> Any | None:
    r = _client()
    if r is not None:
        try:
            raw = r.get(key)
            return loads(raw) if raw is not None else None
        except Exception:
            pass
    with _local_lock:
        hit = _local.get(key)
        if hit is None:
            return None
        expires_at, raw = hit
        if time.time() > expires_at:
            _local.pop(key, None)
            return None
        return loads(raw)


def delete(key: str) -> None:
    r = _client()
    if r is not None:
        try:
            r.delete(key)
        except Exception:
            pass
    with _local_lock:
        _local.pop(key, None)
        _local_zset.pop(key, None)


# ---------------- 有序集合（SSE 补发日志，score=seq） ----------------

def zadd(key: str, mapping: dict[float, Any]) -> None:
    r = _client()
    if r is not None:
        try:
            r.zadd(key, {dumps(member): score for score, member in mapping.items()})
            return
        except Exception:
            pass
    with _local_lock:
        bucket = _local_zset.setdefault(key, {})
        for score, member in mapping.items():
            bucket[float(score)] = dumps(member)


def zrangebyscore(key: str, min_score: float, max_score: float) -> list[Any]:
    """按 score 升序取区间成员（含边界）。"""
    r = _client()
    if r is not None:
        try:
            return [loads(x) for x in r.zrangebyscore(key, min_score, max_score)]
        except Exception:
            pass
    with _local_lock:
        bucket = dict(_local_zset.get(key, {}))
    return [loads(bucket[s]) for s in sorted(bucket) if min_score <= s <= max_score]


def zremrangebyscore(key: str, min_score: float, max_score: float) -> None:
    r = _client()
    if r is not None:
        try:
            r.zremrangebyscore(key, min_score, max_score)
        except Exception:
            pass
    with _local_lock:
        bucket = _local_zset.get(key)
        if bucket:
            for s in [s for s in bucket if min_score <= s <= max_score]:
                bucket.pop(s, None)


def expire(key: str, ttl_s: int) -> None:
    r = _client()
    if r is not None:
        try:
            r.expire(key, ttl_s)
        except Exception:
            pass


def reset_local() -> None:
    """测试用：清空进程内降级存储。"""
    with _local_lock:
        _local.clear()
        _local_zset.clear()
