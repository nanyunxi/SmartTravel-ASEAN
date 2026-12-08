"""P0-1 验收：SSE 主链路的同步重活必须在工作线程执行，不在事件循环线程。

口径：monkeypatch `app.services.itinerary.generate_itinerary` 为记录
`threading.get_ident()` 的假实现，走 AgentFSM.run（SSE 主链路）发一条消息，
断言该假实现所在线程 id != 事件循环线程 id。
"""
from __future__ import annotations

import asyncio
import os
import threading

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import pytest

from app.agent.fsm import AgentFSM
from app.schemas.slots import SlotsIn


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


class _FakeItinerary:
    def __init__(self, plan):
        self.id = 42
        self.plan_json = plan


def _plan() -> dict:
    return {"days": [{"day_index": 1, "date": "2026-12-06", "start_time": "09:00", "end_time": "12:00",
                      "walk_minutes": 20, "cost_cny": 0, "stops": []}]}


def _slots() -> SlotsIn:
    return SlotsIn(days=1,
                   origin={"name": "阳朔县城", "name_zh": "阳朔县城", "lat": 24.776, "lng": 110.494, "poi_id": 13},
                   party={"adults": 2, "elders": 0, "children": 0},
                   locale="vi-VN", start_date="2026-12-06")


@pytest.mark.asyncio
async def test_generate_itinerary_runs_off_event_loop(monkeypatch) -> None:
    """SSE 主链路：generate_itinerary 的执行线程必须 != 事件循环线程。"""
    from app.services import itinerary as svc

    loop_thread_id = threading.get_ident()
    seen_threads: list[int] = []

    async def fake_llm(text, base, locale):
        return _slots()

    monkeypatch.setattr("app.agent.fsm._extract_with_llm", fake_llm)

    def fake_generate(db, slots, locale, **kw):
        seen_threads.append(threading.get_ident())
        return _FakeItinerary(_plan()), {
            "itinerary_id": 42, "plan": _plan(),
            "validator_report": {"passed": True, "verified": True, "errors": [],
                                 "warnings": [], "unverified_segments": [], "reference_based_stops": []},
            "solver_stats": {"feasible": True}, "status": "validated", "warnings": [],
        }

    monkeypatch.setattr("app.agent.fsm.svc.generate_itinerary", fake_generate)

    fsm = AgentFSM(None, _FakeConv(), anon=False, user_id=1)
    events = [ev async for ev in fsm.run({"text": "阳朔一天"})]

    assert [e["event"] for e in events][-1] == "done"
    assert seen_threads, "generate_itinerary 未被调用"
    assert all(t != loop_thread_id for t in seen_threads), (
        f"generate_itinerary 在事件循环线程执行: loop={loop_thread_id}, seen={seen_threads}"
    )


@pytest.mark.asyncio
async def test_render_explanation_runs_off_event_loop(monkeypatch) -> None:
    """EXPLAIN 阶段的 render_explanation（含 DB 查询）同样在工作线程执行。"""
    loop_thread_id = threading.get_ident()
    seen_threads: list[int] = []

    async def fake_llm(text, base, locale):
        return _slots()

    def fake_generate(db, slots, locale, **kw):
        return _FakeItinerary(_plan()), {
            "itinerary_id": 42, "plan": _plan(),
            "validator_report": {"passed": True, "verified": True, "errors": [],
                                 "warnings": [], "unverified_segments": [], "reference_based_stops": []},
            "solver_stats": {"feasible": True}, "status": "validated", "warnings": [],
        }

    def fake_render(db, plan, slots, locale):
        seen_threads.append(threading.get_ident())
        return {"text": "解释文本"}

    monkeypatch.setattr("app.agent.fsm._extract_with_llm", fake_llm)
    monkeypatch.setattr("app.agent.fsm.svc.generate_itinerary", fake_generate)
    monkeypatch.setattr("app.agent.fsm.render_explanation", fake_render)

    fsm = AgentFSM(None, _FakeConv(), anon=False, user_id=1)
    events = [ev async for ev in fsm.run({"text": "阳朔一天"})]

    assert any(e["event"] == "explain_delta" for e in events)
    assert seen_threads, "render_explanation 未被调用"
    assert all(t != loop_thread_id for t in seen_threads), (
        f"render_explanation 在事件循环线程执行: loop={loop_thread_id}, seen={seen_threads}"
    )


def test_all_sync_heavy_calls_wrapped() -> None:
    """grep 式源码守卫：三处同步重活全部经 run_sync 包裹，无遗漏。"""
    import inspect

    from app.agent.fsm import AgentFSM

    src = inspect.getsource(AgentFSM)
    assert "functools.partial(svc.generate_itinerary" in src
    assert "functools.partial(svc.run_validate" in src
    assert src.count("functools.partial(render_explanation") >= 2
    # 不应存在裸调用（行首非 partial 包裹的直接调用）
    assert "rendered = render_explanation(self.db" not in src
    assert "report = svc.run_validate(" not in src
    assert "itinerary, detail = svc.generate_itinerary(" not in src
