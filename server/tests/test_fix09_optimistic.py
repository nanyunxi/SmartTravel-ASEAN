"""FIX-09 回归：乐观并发 session_generation 接入消息端点。"""
from __future__ import annotations

import os

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import pytest

from app.agent.session_service import ConversationSnapshot, SessionService
from app.core.errors import ApiError


class _Conv:
    def __init__(self, gen: int = 1):
        self.id = 7
        self.session_generation = gen
        self.session_state_version = 1
        self.active_state = "EXTRACT"
        self.slots = {"locale": "vi-VN"}
        self.ask_round = 0
        self.user_id = 1
        self.guest_id = None
        self.title = "t"
        self.status = "active"
        self.last_active_at = None


def test_message_in_accepts_session_generation() -> None:
    """契约：MessageIn 接受可选 session_generation 字段。"""
    from app.api.v1.chat import MessageIn

    m = MessageIn(text="hi", session_generation=3)
    assert m.session_generation == 3
    assert MessageIn(text="hi").session_generation is None


def test_check_generation_passes_when_none() -> None:
    """不传 generation 放行（向后兼容）。"""
    snap = ConversationSnapshot.from_conversation(_Conv(gen=5))
    SessionService().check_generation(snap, None)  # 不抛


def test_check_generation_passes_when_match() -> None:
    snap = ConversationSnapshot.from_conversation(_Conv(gen=5))
    SessionService().check_generation(snap, 5)


def test_check_generation_conflict() -> None:
    """过期 generation → 409 SESSION_STATE_CONFLICT，details 带 server_generation。"""
    snap = ConversationSnapshot.from_conversation(_Conv(gen=5))
    with pytest.raises(ApiError) as ei:
        SessionService().check_generation(snap, 3)
    assert ei.value.code == "SESSION_STATE_CONFLICT"
    assert ei.value.status == 409
    assert ei.value.details["details"]["server_generation"] == 5


def test_check_generation_invalid_value() -> None:
    snap = ConversationSnapshot.from_conversation(_Conv(gen=1))
    with pytest.raises(ApiError) as ei:
        SessionService().check_generation(snap, "abc")
    assert ei.value.code == "VALIDATION_ERROR"


def test_accept_bumps_generation() -> None:
    """accept 递增 generation：同一请求内先 check（旧值）后 bump（新值）。"""
    conv = _Conv(gen=1)
    svc = SessionService()

    class _DB:
        def flush(self):
            pass

    svc.accept(_DB(), conv, {"text": "hi"})
    assert conv.session_generation == 2
