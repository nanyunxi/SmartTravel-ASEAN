"""SQLAlchemy 引擎与会话。Redis 不做唯一数据源（§2.3 硬规则 6 层约束）。"""
from __future__ import annotations

from collections.abc import Generator

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings


def make_engine(url: str | None = None):
    s = get_settings()
    return create_engine(url or s.database_url, pool_pre_ping=True, pool_size=5, max_overflow=5)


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
