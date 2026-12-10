"""P1-9 接线测试：智能体执行层真接线，防止"注释宣称已实现、运行时是假的"复发。

覆盖：
1. ScopeGuard.check_tool_call 在 SSE 主链路确实被调用 ≥1 次（防假接线）；
2. tool 事件不再是恒 ok/ms=0 占位，带真实 ms 与 count 字段；
3. 预算耗尽时产出 BUDGET_EXHAUSTED warning，并跳到 PERSIST/done；
4. 源码守卫：fsm.py 无 {"status": "ok", "ms": 0} 占位、无 CompressionService 实例化。
"""
from __future__ import annotations

import os

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import pytest

from app.agent.fsm import AgentFSM
from app.agent.tools.scope_guard import ScopeGuard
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
    return SlotsIn(days=1,
                   origin={"name": "阳朔县城", "name_zh": "阳朔县城", "lat": 24.776, "lng": 110.494, "poi_id": 13},
                   party={"adults": 2, "elders": 0, "children": 0},
                   locale="vi-VN", start_date="2026-12-06")


def _stub_fsm(monkeypatch) -> AgentFSM:
    async def fake_llm(text, base, locale):
        return _slots()

    def fake_generate(db, slots, locale, **kw):
        return _FakeItinerary(_plan()), {
            "itinerary_id": 42, "plan": _plan(),
            "validator_report": {"passed": True, "verified": True, "errors": [],
                                 "warnings": [], "unverified_segments": [], "reference_based_stops": []},
            "solver_stats": {"feasible": True}, "status": "validated", "warnings": [],
        }

    monkeypatch.setattr("app.agent.fsm._extract_with_llm", fake_llm)
    monkeypatch.setattr("app.agent.fsm.svc.generate_itinerary", fake_generate)
    return AgentFSM(None, _FakeConv(), anon=False, user_id=1)


async def _run_through_confirm(fsm: AgentFSM, text: str = "阳朔一天") -> list[dict]:
    """跑完整链路：跳过全部附加追问 → 确认卡 → 点「就按这个生成」→ 求解。

    交互链路：硬必填齐备 → 逐个追问 ASKABLE_EXTRA（start_time / destination /
    lodging_area / meal_pref，一轮一个、均可跳过）→ 需求确认卡 → 求解。
    本辅助函数把附加追问全部用「先用默认」跳过，聚焦验证主链路本身。
    """
    from app.agent import slot_policy
    from tests.fsm_helpers import ASSUME

    awaitable = [ev async for ev in fsm.run({"text": text})]
    extra = set(slot_policy.ASKABLE_EXTRA)
    for _ in range(len(extra) + 1):
        ask = next((e for e in awaitable if e["event"] == "ask"), None)
        if ask is None or ask["data"].get("slot") not in extra:
            break
        slot = ask["data"]["slot"]
        awaitable = [ev async for ev in fsm.run({"choice": {"slot": slot, "value": ASSUME}})]
    ask = next((e for e in awaitable if e["event"] == "ask"), None)
    assert ask is not None and ask["data"].get("slot") == "confirm", "信息齐备后应先出确认卡"
    return [ev async for ev in fsm.run({"choice": {"slot": "confirm", "value": {"__confirm__": True}}})]


@pytest.mark.asyncio
async def test_scope_guard_called_in_main_flow(monkeypatch) -> None:
    """防假接线：ScopeGuard.check_tool_call 必须在 SSE 主链路被真实调用 ≥1 次。"""
    calls = []
    original = ScopeGuard.check_tool_call

    def counting(self, tool_name, args, scope):
        calls.append((tool_name, args))
        return original(self, tool_name, args, scope)

    monkeypatch.setattr(ScopeGuard, "check_tool_call", counting)
    fsm = _stub_fsm(monkeypatch)
    events = await _run_through_confirm(fsm)

    assert len(calls) >= 1, "ScopeGuard.check_tool_call 未在 SSE 主链路被调用（假接线）"
    assert calls[0][0] == "search_facts"
    assert events[-1]["event"] == "done"


@pytest.mark.asyncio
async def test_tool_event_has_count_and_no_fake_placeholder(monkeypatch) -> None:
    """tool 事件带 count 字段；db=None 时 count=0 如实反映，不再是恒 ok/ms=0 假数据。"""
    fsm = _stub_fsm(monkeypatch)
    events = await _run_through_confirm(fsm)
    tool_events = [e for e in events if e["event"] == "tool"]
    assert tool_events, "tool 事件丢失"
    te = tool_events[0]["data"]
    assert te["name"] == "search_facts"
    assert te["status"] in ("ok", "rejected", "skipped")
    # ok 为真实执行结果，必带 count（不再恒 ms=0）；skipped/rejected 如实标记原因
    if te["status"] == "ok":
        assert "count" in te
    else:
        assert "code" in te


@pytest.mark.asyncio
async def test_budget_exhausted_emits_warning_and_skips(monkeypatch) -> None:
    """预算耗尽 → BUDGET_EXHAUSTED warning + 直接 PERSIST/done，事件序列合法。

    注意：预算必须在**用户确认之后**才耗尽。若一开始就耗尽，链路会停在确认卡前
    （EXTRACT 阶段不检查预算），测不到 RETRIEVE 前的预算闸门。
    """
    fsm = _stub_fsm(monkeypatch)
    # 先跑完抽取；硬必填齐备后逐个追问附加项，全部跳过才到确认卡
    from app.agent import slot_policy
    from tests.fsm_helpers import ASSUME

    awaitable = [ev async for ev in fsm.run({"text": "阳朔一天"})]
    extra = set(slot_policy.ASKABLE_EXTRA)
    for _ in range(len(extra) + 1):
        ask = next((e for e in awaitable if e["event"] == "ask"), None)
        if ask is None or ask["data"].get("slot") not in extra:
            break
        awaitable = [ev async for ev in fsm.run(
            {"choice": {"slot": ask["data"]["slot"], "value": ASSUME}}
        )]
    ask = next(e for e in awaitable if e["event"] == "ask")
    assert ask["data"]["slot"] == "confirm"
    fsm.runner.budget.total_timeout_s = -1  # 确认后立即耗尽
    events = [ev async for ev in fsm.run({"choice": {"slot": "confirm", "value": {"__confirm__": True}}})]
    names = [e["event"] for e in events]
    assert "BUDGET_EXHAUSTED" in [e["data"].get("code") for e in events if e["event"] == "warning"]
    # 预算门在 RETRIEVE 前触发：无 plan/explain，但 done 正常收尾
    assert "plan" not in names
    assert names[-1] == "done"


def test_no_fake_tool_or_compression_in_source() -> None:
    """源码守卫：无恒 ok 占位、无 CompressionService 实例化。"""
    import inspect

    from app.agent.fsm import AgentFSM

    src = inspect.getsource(AgentFSM)
    assert '"status": "ok", "ms": 0' not in src
    assert "CompressionService" not in src
