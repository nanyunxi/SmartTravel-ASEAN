"""FIX-01 回归：同步求解重活必须经 anyio.to_thread.run_sync 移出事件循环。

伪造一个耗时 solve（monkeypatch svc.generate_itinerary 内 time.sleep(1)），
同时跑 SSE 求解与一个轻量并发任务，断言轻量任务在 1s 内完成——
若求解仍在事件循环上同步执行，事件循环被占满，该任务必然被拖过 1s。
"""
from __future__ import annotations

import asyncio
import os
import time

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
        # EXPLAIN 阶段要把行程状态传给 render_explanation，桩件必须带这个属性
        self.status = "validated"


def _plan() -> dict:
    return {"days": [{"day_index": 1, "date": "2026-12-06", "start_time": "09:00", "end_time": "12:00",
                      "walk_minutes": 20, "cost_cny": 0, "stops": []}]}


def _slots() -> SlotsIn:
    return SlotsIn(days=1, origin={"name": "阳朔县城", "name_zh": "阳朔县城", "lat": 24.776, "lng": 110.494, "poi_id": 13},
                   party={"adults": 2, "elders": 0, "children": 0}, locale="vi-VN", start_date="2026-12-06")


@pytest.mark.asyncio
async def test_slow_solve_does_not_block_event_loop(monkeypatch) -> None:

    async def fake_llm(text, base, locale):
        return _slots()

    monkeypatch.setattr("app.agent.fsm._extract_with_llm", fake_llm)

    def slow_generate(db, slots, locale, **kw):
        # 模拟耗时求解重活：1s
        time.sleep(1.0)
        return _FakeItinerary(_plan()), {"itinerary_id": 42, "plan": _plan(),
                                         "validator_report": {"passed": True, "verified": True, "errors": [],
                                                              "warnings": [], "unverified_segments": [],
                                                              "reference_based_stops": []},
                                         "solver_stats": {"feasible": True}, "status": "validated", "warnings": []}

    monkeypatch.setattr("app.agent.fsm.svc.generate_itinerary", slow_generate)

    fsm = AgentFSM(None, _FakeConv(), anon=False, user_id=1)

    # 并发：SSE 求解（后台）与轻量并发任务（前台）
    solve_task = asyncio.create_task(_drain(fsm.run({"text": "阳朔一天"})))
    # 事件循环若被同步求解占满，这里等待 0.2s 的轻量任务会被拖到 ≥1s
    t0 = time.monotonic()
    await asyncio.sleep(0.2)
    light_elapsed = time.monotonic() - t0
    await asyncio.wait_for(solve_task, timeout=5)

    assert light_elapsed < 1.0, f"事件循环被求解阻塞：轻量任务耗时 {light_elapsed:.3f}s（求解未移出循环）"


async def _drain(gen):
    async for _ in gen:
        pass


def test_fsm_solve_uses_run_sync_source() -> None:
    """源码守卫：_solve 与 _run_conflict_choice 内同步重活须经 to_thread.run_sync 包裹。"""
    import inspect

    src = inspect.getsource(AgentFSM)
    assert "anyio.to_thread.run_sync" in src
    # generate_itinerary / run_validate 的调用都不得裸同步执行
    assert src.count("run_sync(") >= 2
    assert "functools.partial(svc.generate_itinerary" in src
    assert "functools.partial(svc.run_validate" in src
