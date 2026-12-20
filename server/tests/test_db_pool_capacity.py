"""连接池容量回归测试（2026-12-20 压测发现）。

**真实故障**：压测 8 并发 SSE 时服务整体挂死 30 秒，日志：
    QueuePool limit of size 5 overflow 5 reached, connection timed out, timeout 30.00

根因：`make_engine` 硬编码 `pool_size=5, max_overflow=5`（合计 10 连接）。
SSE 是长连接，**每个在途请求占用一个连接直到流结束**——
10 个连接意味着约 10 个并发用户就把服务打挂。

修复：连接数改为可配置（`DB_POOL_SIZE` / `DB_MAX_OVERFLOW` /
`DB_POOL_TIMEOUT` / `DB_POOL_RECYCLE`），默认 10+20=30；
`pool_timeout` 从 30s 降到 10s（快速失败优于让用户干等）。
"""
from __future__ import annotations

import os

os.environ.setdefault("APP_SECRET", "test-secret-32-bytes-long-enough")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

from app.core.config import Settings  # noqa: E402
from app.core.db import make_engine  # noqa: E402


def _pool():
    return make_engine().pool


# ---------------- 默认值 ----------------

def test_pool_size_default_is_10() -> None:
    """常驻连接 10 个（原先 5 个，8 并发就打挂）。"""
    assert _pool().size() == 10


def test_max_overflow_default_is_20() -> None:
    """峰值可再借 20 个 → 合计 30，够 20+ 并发。"""
    assert _pool()._max_overflow == 20


def test_total_capacity_at_least_30() -> None:
    """**核心断言**：总容量必须 ≥30，否则并发用户稍多就挂。"""
    p = _pool()
    assert p.size() + p._max_overflow >= 30


def test_pool_timeout_is_10_not_30() -> None:
    """池满时 10 秒快速失败——让用户看到"稍后重试"而不是干等 30 秒后 500。"""
    assert _pool()._timeout == 10


def test_pool_recycle_configured() -> None:
    """定期回收，避免拿到被服务端/防火墙掐断的坏连接。"""
    assert _pool()._recycle == 1800


def test_pool_pre_ping_enabled() -> None:
    """取连接前探活（长连接场景必需）。"""
    assert _pool()._pre_ping is True


# ---------------- 可配置 ----------------

def test_pool_size_configurable(monkeypatch) -> None:
    monkeypatch.setenv("DB_POOL_SIZE", "42")
    s = Settings()
    assert s.db_pool_size == 42


def test_max_overflow_configurable(monkeypatch) -> None:
    monkeypatch.setenv("DB_MAX_OVERFLOW", "99")
    s = Settings()
    assert s.db_max_overflow == 99


def test_pool_timeout_configurable(monkeypatch) -> None:
    monkeypatch.setenv("DB_POOL_TIMEOUT", "3")
    s = Settings()
    assert s.db_pool_timeout == 3


def test_settings_expose_all_pool_fields() -> None:
    """四个池参数都必须在 Settings 上，否则 `make_engine` 的 getattr 会静默用默认值。"""
    s = Settings()
    for field in ("db_pool_size", "db_max_overflow", "db_pool_timeout", "db_pool_recycle"):
        assert hasattr(s, field), f"Settings 缺 {field}"
        assert isinstance(getattr(s, field), int)
