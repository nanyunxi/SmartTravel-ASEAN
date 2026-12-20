"""SQLAlchemy 引擎与会话。Redis 不做唯一数据源（§2.3 硬规则 6 层约束）。"""
from __future__ import annotations

from collections.abc import Generator, Iterator
from contextlib import contextmanager

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings


def make_engine(url: str | None = None):
    """构造引擎。

    **连接池可配置（2026-12-20 压测修复）**：
    原先硬编码 `pool_size=5, max_overflow=5`（合计 10 个连接）。实测 8 并发 SSE
    请求就把池耗尽——`QueuePool limit of size 5 overflow 5 reached`，整个服务
    30 秒超时不可用。SSE 是长连接，每个在途请求占一个连接，10 个连接意味着
    **约 10 个并发用户就会打挂服务**。

    新默认值（`DB_POOL_SIZE` / `DB_MAX_OVERFLOW` 可覆盖）：
    - pool_size=10：常驻连接，覆盖日常并发；
    - max_overflow=20：峰值最多 30 个，够 20+ 并发用户；
    - pool_timeout=10：**从 30 秒降到 10 秒**——池满时快速失败，让用户看到
      "稍后重试"而不是干等 30 秒后拿到 500（等待比失败更伤体验）；
    - pool_recycle=1800：避免 PG 侧空闲连接被防火墙/服务端掐断后拿到坏连接。
    """
    s = get_settings()
    return create_engine(
        url or s.database_url,
        pool_pre_ping=True,
        pool_size=int(getattr(s, "db_pool_size", 10)),
        max_overflow=int(getattr(s, "db_max_overflow", 20)),
        pool_timeout=int(getattr(s, "db_pool_timeout", 10)),
        pool_recycle=int(getattr(s, "db_pool_recycle", 1800)),
    )


_engine = None
_session_factory: sessionmaker | None = None


def get_engine():
    global _engine, _session_factory
    if _engine is None:
        _engine = make_engine()
        _session_factory = sessionmaker(bind=_engine, expire_on_commit=False)
    return _engine


def get_db() -> Generator[Session, None, None]:
    get_engine()
    assert _session_factory is not None
    db = _session_factory()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def new_session() -> Session:
    """新开一个独立会话。

    请求级 `get_db` 在端点返回响应（尤其 `StreamingResponse`）之后、响应体开始流式之前
    就已 commit+close（FastAPI 依赖收尾先于生成器执行）。SSE 这类长生命周期场景必须
    自开会话，否则流内的写入会落在已关闭的会话上、无法落库。
    """
    get_engine()
    assert _session_factory is not None
    return _session_factory()


@contextmanager
def session_scope() -> Iterator[Session]:
    """非请求上下文（调度器 / 后台脚本）专用。

    `get_db` 是 FastAPI 依赖风格生成器：yield 之后的 commit/rollback/close 只在生成器被
    耗尽或关闭时才执行，`next(get_db())` 会令生成器永久挂起——后台任务永不 commit、
    Session 永不 close，导致写入随连接回收被回滚、连接池耗尽挂死。这里用 `with` 保证
    退出时 commit、异常时 rollback 并向上抛，始终关闭连接。
    """
    get_engine()
    assert _session_factory is not None
    db = _session_factory()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
