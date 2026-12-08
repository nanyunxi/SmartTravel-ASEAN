"""验证智能体落地模块真正接入运行时（不只是单测通过）。

覆盖：FSM 注入 runner/memory/compression/scope 实例、contextvar 上下文、
session_service 在 run_stream 里 accept/commit、scope_guard 拦截非法 choice。
"""
from __future__ import annotations

import os

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import pytest

from app.agent.fsm import AgentFSM, _LightSnapshot, _fsm_context
from app.agent.runner import Runner
from app.agent.memory import MemoryService
from app.agent.tools.scope_guard import ScopeGuard, TravelScope


class _FakeConv:
    def __init__(self):
        self.id = 7
        self.user_id = 1
        self.guest_id = None
        self.title = "新对话"
        self.ask_round = 0
        self.slots = {"locale": "vi-VN", "start_date": "2026-12-06"}
        self.session_generation = 1
        self.session_state_version = 1
        self.active_state = "EXTRACT"
        self.last_active_at = None


def test_fsm_injects_landing_modules() -> None:
    fsm = AgentFSM(None, _FakeConv(), user_id=1)
    assert isinstance(fsm.runner, Runner)
    assert isinstance(fsm.memory, MemoryService)
    # P1-9：CompressionService 本迭代不接（默认关闭），不再实例化；
    # 滚动摘要为后续项（蓝图 §9.3），启用时在 EXTRACT 上下文组装处接入。
    assert not hasattr(fsm, "compression")
    assert isinstance(fsm.scope_guard, ScopeGuard)
    assert isinstance(fsm._scope, TravelScope)


@pytest.mark.asyncio
async def test_fsm_contextvar_set_during_run(monkeypatch) -> None:
    """run() 期间 contextvar 指向当前实例，结束后复位（预算/trace/记忆可注入）。"""
    fsm = AgentFSM(None, _FakeConv(), user_id=1)
    seen = []

    async def fake_inner(self, inp):
        seen.append(_fsm_context.get())
        yield {"event": "done", "data": {"awaiting_user": False}}

    monkeypatch.setattr(AgentFSM, "_run_inner", fake_inner)
    events = [e async for e in fsm.run({"text": "hi"})]
    assert seen[0] is fsm
    assert _fsm_context.get() is None  # 结束后复位


@pytest.mark.asyncio
async def test_fsm_rejects_illegal_slot_mutation_in_choice() -> None:
    """choice 里塞顶层 days 等键被视为越权改槽位，直接 error。"""
    fsm = AgentFSM(None, _FakeConv(), user_id=1)
    events = [e async for e in fsm._apply_choice_and_continue(
        {"slot": "days", "value": 2, "days": 99}  # 顶层 days 为越权
    )]
    assert events[0]["event"] == "error"
    assert events[0]["data"]["code"] == "SCOPE_VIOLATION"


def test_chat_service_wires_session_service() -> None:
    """run_stream 源码里确实调用 SessionService.accept / commit_state（防"只建不接"）。"""
    import inspect

    from app.services import chat

    src = inspect.getsource(chat.run_stream)
    assert "SessionService" in src
    assert "sessions.accept" in src
    assert "sessions.commit_state" in src


def test_fsm_runner_budget_used_in_extract(monkeypatch) -> None:
    """预算耗尽时抽取直接跳过，不发起 LLM 调用（落地设计 §4）。"""
    from app.agent import fsm as fsm_mod

    fsm = AgentFSM(None, _FakeConv(), user_id=1)
    fsm.runner.budget.total_timeout_s = -1  # 立即耗尽
    token = _fsm_context.set(fsm)
    try:
        result = _run_sync(fsm_mod._extract_with_llm("hi", None, "vi-VN"))
        assert result is None
    finally:
        _fsm_context.reset(token)


def _run_sync(coro):
    import asyncio

    return asyncio.new_event_loop().run_until_complete(coro)
