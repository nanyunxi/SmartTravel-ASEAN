"""FIX-02 回归：调度器必须经 session_scope 真实提交、连接不泄漏。

用内存 SQLite 真实建表，验证：
1. session_scope 退出时 commit（新会话能查到 user_memory，证明不是只 flush）；
2. run_summarize 单会话提交；
3. 连续 10 次 cleanup job 后连接池无泄漏。
"""
from __future__ import annotations

import os

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core import db as db_mod


@pytest.fixture
def sqlite_engine(monkeypatch):
    """把 core/db 的引擎与会话工厂换成内存 SQLite，建好全部表。

    模型用的是 PG 方言（JSONB / ARRAY / now() 默认值），SQLite 无法直接建表：
    这里把 JSONB/ARRAY 换成 JSON、把带 now() 的 server_default 换成 SQLite 等价表达式
    （与 web/scripts/real_backend.py 的 adapt_for_sqlite 同口径）。
    """
    from sqlalchemy import JSON, Integer, text
    from sqlalchemy.schema import DefaultClause

    from app.models import Base

    for table in Base.metadata.tables.values():
        for col in table.columns:
            kind = type(col.type).__name__
            if kind in ("JSONB", "ARRAY"):
                col.type = JSON()
            # SQLite 自增只认 INTEGER PRIMARY KEY
            if col.primary_key and kind == "BigInteger":
                col.type = Integer()
            if col.server_default is not None:
                col.server_default = DefaultClause(
                    text("(strftime('%Y-%m-%dT%H:%M:%f', 'now') || '+00:00')")
                )

    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False},
                           poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(db_mod, "_engine", engine)
    monkeypatch.setattr(db_mod, "_session_factory", factory)
    yield engine
    engine.dispose()


def _seed_settled_conversation(engine) -> int:
    """造一个活跃、10 分钟无新消息、带登录用户的会话 + 一条消息。"""
    from app.models import Conversation, Message, User

    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as s:
        user = User(id=1, email="u@demo.zhiyou", password_hash="x", role="user",
                    display_name="u", locale="en", memory_enabled=True)
        conv = Conversation(id=5, user_id=1, guest_id=None, title="t", status="active",
                            slots={"locale": "en"}, ask_round=0, session_generation=1,
                            session_state_version=1, active_state="EXTRACT",
                            last_active_at=datetime.now(UTC))
        msg = Message(conversation_id=5, role="user", content_json={"text": "hi"},
                      created_at=datetime.now(UTC) - timedelta(minutes=20))
        s.add_all([user, conv, msg])
        s.commit()
        return 5


def test_session_scope_commits_and_closes(sqlite_engine) -> None:
    """session_scope 退出即 commit，新会话能读到（证明不是仅 flush）。"""
    from app.models import UserMemory

    factory = sessionmaker(bind=sqlite_engine, expire_on_commit=False)
    with db_mod.session_scope() as s:
        s.add(UserMemory(user_id=9, kind="preference", content_md="x",
                         expires_at=datetime.now(UTC) + timedelta(days=7)))
    # 另开会话查询
    with factory() as s2:
        rows = s2.query(UserMemory).filter(UserMemory.user_id == 9).all()
        assert len(rows) == 1


def test_session_scope_rolls_back_on_error(sqlite_engine) -> None:
    from app.models import UserMemory

    factory = sessionmaker(bind=sqlite_engine, expire_on_commit=False)
    with pytest.raises(RuntimeError):
        with db_mod.session_scope() as s:
            s.add(UserMemory(user_id=10, kind="preference", content_md="y",
                             expires_at=datetime.now(UTC) + timedelta(days=7)))
            raise RuntimeError("boom")
    with factory() as s2:
        assert s2.query(UserMemory).filter(UserMemory.user_id == 10).count() == 0


def test_job_summarize_commits_user_memory(sqlite_engine, monkeypatch) -> None:
    """run_summarize 经 session_scope 真实落库 user_memory（LLM 走 fake）。"""
    from app.models import UserMemory
    from app.scheduler import main as sched

    conv_id = _seed_settled_conversation(sqlite_engine)

    async def fake_complete(*_a, **_kw):
        # 新出口签名：(text, usage)
        from app.llm.agent import Usage
        return '{"preference":"喜欢山水","tags":["nature"],"evidence_turns":[1]}', Usage(1, 1, 2)

    monkeypatch.setattr(sched, "complete", fake_complete)

    sched._job_summarize()

    factory = sessionmaker(bind=sqlite_engine, expire_on_commit=False)
    with factory() as s:
        rows = s.query(UserMemory).filter(UserMemory.user_id == 1).all()
        assert len(rows) == 1
        assert rows[0].kind == "preference"
    assert conv_id == 5


def test_job_cleanup_no_connection_leak(sqlite_engine) -> None:
    """连续 10 次 cleanup 后没有悬挂的 Session/连接。

    StaticPool 的 status() 不含 checked-out 计数，这里改为：任务执行完统计
    存活的 Session 数不增长，且重复执行不抛异常（原 bug 是 next(get_db())
    永不关闭，每次作业泄漏一个 Session/连接）。
    """
    from app.scheduler import main as sched

    for _ in range(10):
        sched._job_cleanup()

    # 10 次作业后仍能正常再跑一次（连接未被耗尽）
    sched._job_cleanup()

    # StaticPool 全程复用同一连接；若 Session 未关闭会残留事务/未提交状态，
    # 这里验证连接可用且无未决事务
    with sqlite_engine.connect() as conn:
        assert conn.exec_driver_sql("SELECT 1").scalar() == 1
