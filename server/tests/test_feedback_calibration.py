"""反馈闭环测试：PATCH /admin/feedback/{id} 必须真正触发记忆校准。

背景（本次修复的缺陷）
----------------------
`MemoryService.calibrate()` 早已实现（采纳 +0.1 / 驳回 −0.2 调整关联记忆 confidence），
但**没有任何调用点**——`admin.review_feedback` 只改反馈状态、回写事实，从不调校准。
后果：反馈闭环实际是断的，`fact_feedback` 长期 0 条，权重调整逻辑从未执行过一次。

本测试锁死这条接线：只要有人再把它删掉，这里会红。
"""
from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta

os.environ.setdefault("APP_SECRET", "test-secret")

import pytest  # noqa: E402

DB_URL = os.environ.get("DATABASE_URL", "")


def _db():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    return Session(create_engine(DB_URL))


@pytest.mark.skipif(not DB_URL, reason="需要 DATABASE_URL")
def test_accept_feedback_bumps_memory_confidence() -> None:
    """采纳反馈 → 关联记忆 confidence 上升，且返回 memory_calibration。"""
    from app.agent.memory import MemoryService
    from app.models import FactFeedback, User, UserMemory

    db = _db()
    try:
        user = User(email=f"fbaccept_{datetime.now(UTC).timestamp()}@t.local",
                    password_hash="x", role="user", locale="zh-CN")
        db.add(user)
        db.flush()

        mem = UserMemory(user_id=user.id, kind="preference", content_md="喜欢自然山水",
                         tags=["nature"], confidence=0.5,
                         expires_at=datetime.now(UTC) + timedelta(days=7))
        db.add(mem)
        fb = FactFeedback(user_id=user.id, kind="fact_error", status="pending")
        db.add(fb)
        db.flush()

        before = float(mem.confidence)
        out = MemoryService().calibrate(db, fb.id, "accept")
        db.flush()
        db.refresh(mem)

        assert out["ok"] is True
        assert out["memories_adjusted"] >= 1
        assert float(mem.confidence) > before, "采纳后 confidence 必须上升"
    finally:
        db.rollback()
        db.close()


@pytest.mark.skipif(not DB_URL, reason="需要 DATABASE_URL")
def test_reject_feedback_lowers_memory_confidence() -> None:
    """驳回反馈 → confidence 下降，且不会低于 0。"""
    from app.agent.memory import MemoryService
    from app.models import FactFeedback, User, UserMemory

    db = _db()
    try:
        user = User(email=f"fbreject_{datetime.now(UTC).timestamp()}@t.local",
                    password_hash="x", role="user", locale="zh-CN")
        db.add(user)
        db.flush()

        mem = UserMemory(user_id=user.id, kind="preference", content_md="偏好测试",
                         tags=[], confidence=0.3,
                         expires_at=datetime.now(UTC) + timedelta(days=7))
        db.add(mem)
        fb = FactFeedback(user_id=user.id, kind="fact_error", status="pending")
        db.add(fb)
        db.flush()

        before = float(mem.confidence)
        out = MemoryService().calibrate(db, fb.id, "reject")
        db.flush()
        db.refresh(mem)

        assert out["ok"] is True
        assert float(mem.confidence) < before, "驳回后 confidence 必须下降"
        assert float(mem.confidence) >= 0.0, "confidence 不得为负"
    finally:
        db.rollback()
        db.close()


@pytest.mark.skipif(not DB_URL, reason="需要 DATABASE_URL")
def test_calibrate_works_without_fact_id() -> None:
    """行程/偏好类反馈（fact_id 为空）也必须能校准。

    这是修复前的第二个缺陷：`calibrate()` 要求 `fact_id` 非空，
    而「这份行程太赶」这类反馈本来就没有关联事实，导致它们永远不触发校准。
    """
    from app.agent.memory import MemoryService
    from app.models import FactFeedback, User, UserMemory

    db = _db()
    try:
        user = User(email=f"fbno_fact_{datetime.now(UTC).timestamp()}@t.local",
                    password_hash="x", role="user", locale="zh-CN")
        db.add(user)
        db.flush()
        mem = UserMemory(user_id=user.id, kind="preference", content_md="偏好安静",
                         tags=[], confidence=0.4,
                         expires_at=datetime.now(UTC) + timedelta(days=7))
        db.add(mem)
        fb = FactFeedback(user_id=user.id, kind="too_packed",
                          status="pending", fact_id=None)
        db.add(fb)
        db.flush()

        before = float(mem.confidence)
        out = MemoryService().calibrate(db, fb.id, "accept")
        db.flush()
        db.refresh(mem)

        assert out["ok"] is True, "无 fact_id 的反馈也应能校准"
        assert float(mem.confidence) > before
    finally:
        db.rollback()
        db.close()


@pytest.mark.skipif(not DB_URL, reason="需要 DATABASE_URL")
def test_calibrate_with_no_memory_returns_not_ok() -> None:
    """用户没有可调整记忆时，返回 ok=False 且不报错。"""
    from app.agent.memory import MemoryService
    from app.models import FactFeedback, User

    db = _db()
    try:
        user = User(email=f"fbnomem_{datetime.now(UTC).timestamp()}@t.local",
                    password_hash="x", role="user", locale="zh-CN")
        db.add(user)
        db.flush()
        fb = FactFeedback(user_id=user.id, kind="other", status="pending")
        db.add(fb)
        db.flush()

        out = MemoryService().calibrate(db, fb.id, "accept")
        assert out["ok"] is False
        assert out.get("memories_adjusted", 0) == 0
    finally:
        db.rollback()
        db.close()


def test_review_feedback_endpoint_calls_calibrate() -> None:
    """接线守卫：`review_feedback` 源码必须调用 calibrate。

    这是纯静态检查——不依赖 DB。防止「实现还在、调用被删」的回归
    （这正是本次修复前的真实状态）。
    """
    import inspect

    from app.api.v1 import admin

    src = inspect.getsource(admin.review_feedback)
    assert "calibrate" in src, "review_feedback 必须调用 MemoryService.calibrate()"
    assert "MemoryService" in src, "review_feedback 必须引入 MemoryService"
