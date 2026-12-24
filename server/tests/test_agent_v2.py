"""架构重构（Stage 0–3）新增测试。

覆盖：
- Stage 0：SSE 11 种事件契约 golden 快照、`SlotsIn` / `PlanningBrief` schema 快照；
- Stage 1：确定性规划服务 solve/validate/plan（含 origin 硬约束、3 轮修复上限）；
- Stage 2：主对话 Agent 工具（submit_brief 交接门槛、update_brief 合并、ask_slot 追问）；
- Stage 3：灰度开关（默认旧 FSM）、V2 文本链路的 SSE 事件序列（事实问答 / 缺出发地追问 / 纠正）。

全部不依赖真实 PG / Redis / LLM，用脚本化假模型与桩 DB 驱动。
"""
from __future__ import annotations

import os
from typing import Any

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import pytest  # noqa: E402
from langchain_core.language_models.chat_models import BaseChatModel  # noqa: E402
from langchain_core.messages import AIMessage  # noqa: E402
from langchain_core.outputs import ChatGeneration, ChatResult  # noqa: E402

from app.agent import dialogue_graph, dispatcher  # noqa: E402
from app.agent.dispatcher import _FsmController, _V2Controller, build_controller  # noqa: E402
from app.agent.sse_adapter import SSE_EVENTS, normalize  # noqa: E402
from app.core import kv  # noqa: E402
from app.core.errors import ApiError  # noqa: E402
from app.schemas.brief import PlanningBrief  # noqa: E402
from app.schemas.slots import OriginIn, SlotsIn  # noqa: E402
from app.services import planning  # noqa: E402

# ---------------------------------------------------------------- 桩

class _FakeQuery:
    def __init__(self, rows):
        self._rows = rows

    def filter(self, *a, **k):
        return self

    def order_by(self, *a, **k):
        return self

    def limit(self, n):
        return self

    def all(self):
        return self._rows

    def first(self):
        return self._rows[0] if self._rows else None


class _FakeDB:
    def __init__(self, messages=None, pois=None):
        self.messages = messages or []
        self.pois = pois or []

    def query(self, model):
        if model.__name__ == "Message":
            return _FakeQuery(self.messages)
        return _FakeQuery(self.pois)

    def get(self, model, ident):
        return None


class _FakeConv:
    def __init__(self, slots=None, conv_id=1):
        self.slots = slots if slots is not None else SlotsIn(locale="zh-CN").model_dump()
        self.id = conv_id


class _ScriptedChatModel(BaseChatModel):
    replies: list = []

    def __init__(self, replies: list[AIMessage], **kwargs: Any) -> None:
        super().__init__(replies=list(replies), **kwargs)

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools, **kwargs):  # type: ignore[override]
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):  # type: ignore[override]
        msg = self.replies.pop(0) if self.replies else AIMessage(content="（无更多回复）")
        return ChatResult(generations=[ChatGeneration(message=msg)])

    async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs):  # type: ignore[override]
        return self._generate(messages, stop, run_manager, **kwargs)


def _model(*replies: AIMessage) -> _ScriptedChatModel:
    return _ScriptedChatModel(list(replies))


def _tool_call(name: str, args: dict, call_id: str = "c1") -> AIMessage:
    return AIMessage(content="", tool_calls=[
        {"name": name, "args": args, "id": call_id, "type": "tool_call"}
    ])


def _origin() -> OriginIn:
    return OriginIn(name="桂林", name_zh="桂林", lat=25.27, lng=110.29)


@pytest.fixture(autouse=True)
def _reset_kv():
    kv.reset_local()
    yield


# ---------------------------------------------------------------- Stage 0：契约 golden

def test_sse_event_set_is_exactly_the_11_contract_events() -> None:
    assert SSE_EVENTS == frozenset({
        "state", "slots", "ask", "locale", "tool", "plan",
        "conflict", "explain_delta", "warning", "done", "error",
    })


def test_sse_adapter_rejects_unknown_event() -> None:
    with pytest.raises(ValueError):
        normalize({"event": "not_a_real_event", "data": {}})


def test_slots_in_schema_snapshot_unchanged() -> None:
    """SlotsIn 契约快照：字段与默认值不得被重构改动（前端/OpenAPI 对齐）。"""
    s = SlotsIn()
    assert s.days == 1
    assert s.origin is None
    assert s.party.adults == 1 and s.party.elders == 0 and s.party.children == 0
    assert s.rhythm == "relaxed"
    assert s.locale == "vi-VN"
    assert s.start_time == "09:00"
    assert s.destination == [] and s.max_cities == 1
    fields = set(SlotsIn.model_fields)
    assert {"days", "origin", "party", "budget_cny", "diet", "interests", "rhythm",
            "must_visit", "locale", "start_date", "start_time", "destination",
            "max_cities", "lodging_area", "meal_pref"} <= fields


def test_planning_brief_wraps_slots_without_mutating_it() -> None:
    slots = SlotsIn(days=3, locale="zh-CN")
    brief = PlanningBrief(slots=slots, intent="new", ready=True)
    assert brief.slots.days == 3
    assert brief.intent == "new"
    assert brief.missing_required() == ["origin"]
    assert not brief.is_ready()  # origin 未确认 → 不可交接
    brief2 = brief.with_slots(SlotsIn(days=3, locale="zh-CN", origin=None))
    assert brief2.slots.days == 3


# ---------------------------------------------------------------- Stage 1：规划服务

def test_planning_solve_requires_confirmed_origin() -> None:
    brief = PlanningBrief(slots=SlotsIn(days=2), ready=True)
    with pytest.raises(ApiError):
        planning.solve(brief, db=_FakeDB())


@pytest.mark.asyncio
async def test_planning_plan_repair_is_bounded_to_three_rounds(monkeypatch) -> None:
    """校验不通过 → 有限次修复（上限 3 轮），仍失败明确告知、不静默交付。"""
    calls = {"solve": 0, "validate": 0}

    def fake_solve(brief, *, db, facts=None, relax_budget=False, relax_walk=False):
        calls["solve"] += 1
        return planning.PlanResult(plan={"days": [{"day_index": 1, "stops": []}]},
                                   status="validated", relax_budget=relax_budget)

    def fake_validate(brief, plan, *, db, facts=None):
        calls["validate"] += 1
        # 1 次严格 + 3 次放宽修复：前 3 次校验失败，第 4 次通过
        ok = calls["validate"] >= 4
        return planning.ValidationResult(ok=ok, errors=[] if ok else ["WINDOW_VIOLATION"],
                                         report={"errors": [] if ok else [{"code": "WINDOW_VIOLATION"}]})

    monkeypatch.setattr(planning, "solve", fake_solve)
    monkeypatch.setattr(planning, "validate", fake_validate)
    outcome = await planning.plan(
        PlanningBrief(slots=SlotsIn(days=2, origin=_origin()), ready=True), db=_FakeDB())
    assert outcome.ok is True
    assert calls["solve"] == 4          # 1 严格 + 3 修复
    assert calls["validate"] == 4
    assert len(outcome.trace) >= 4


@pytest.mark.asyncio
async def test_planning_plan_reports_failure_honestly(monkeypatch) -> None:
    """修复上限内仍失败 → ok=False + 明确告知，不静默交付。"""
    def fake_solve(brief, *, db, facts=None, relax_budget=False, relax_walk=False):
        return planning.PlanResult(plan={"days": [{"day_index": 1, "stops": []}]}, status="failed")

    def fake_validate(brief, plan, *, db, facts=None):
        return planning.ValidationResult(ok=False, errors=["WINDOW_VIOLATION"],
                                         report={"errors": [{"code": "WINDOW_VIOLATION"}]})

    monkeypatch.setattr(planning, "solve", fake_solve)
    monkeypatch.setattr(planning, "validate", fake_validate)
    outcome = await planning.plan(
        PlanningBrief(slots=SlotsIn(days=2, origin=_origin()), ready=True), db=_FakeDB())
    assert outcome.ok is False
    assert outcome.message
    assert len(outcome.trace) >= 1


# ---------------------------------------------------------------- Stage 2：对话 Agent 工具

def _make_runtime(db=None, slots=None) -> dialogue_graph.DialogueRuntime:
    return dialogue_graph.DialogueRuntime(
        db=db or _FakeDB(), locale="zh-CN", conv_id=1,
        brief=PlanningBrief(slots=slots or SlotsIn(locale="zh-CN"), language="zh-CN"),
    )


@pytest.mark.asyncio
async def test_submit_brief_rejects_incomplete_brief() -> None:
    """红线 1：origin 未确认不得进入求解，工具必须拒绝并引导追问。"""
    runtime = _make_runtime()
    tools = {t.name: t for t in dialogue_graph._make_dialogue_tools(runtime)}
    result = await tools["submit_brief"].ainvoke({
        "slots": SlotsIn(days=2, locale="zh-CN").model_dump(), "ready": True,
    })
    assert "信息不齐备" in result
    assert "origin" in result
    assert runtime.plan_produced is False


@pytest.mark.asyncio
async def test_submit_brief_success_emits_plan_event(monkeypatch) -> None:
    runtime = _make_runtime(slots=SlotsIn(days=2, origin=_origin(), locale="zh-CN"))

    async def fake_plan(brief, *, db, facts=None, max_repairs=3):
        return planning.PlanOutcome(
            ok=True,
            plan=planning.PlanResult(plan={"days": [{"day_index": 1, "stops": []}]},
                                     status="validated"),
            validation=planning.ValidationResult(ok=True),
        )

    monkeypatch.setattr(planning, "plan", fake_plan)
    monkeypatch.setattr(planning, "persist_result", lambda *a, **k: 42)
    tools = {t.name: t for t in dialogue_graph._make_dialogue_tools(runtime)}
    result = await tools["submit_brief"].ainvoke({
        "slots": SlotsIn(days=2, origin=_origin(), locale="zh-CN").model_dump(),
        "ready": True,
    })
    assert "行程已生成" in result
    assert runtime.plan_produced is True
    assert any(e["event"] == "plan" for e in runtime.events)


@pytest.mark.asyncio
async def test_update_brief_merges_and_emits_slots_event() -> None:
    runtime = _make_runtime(slots=SlotsIn(days=3, locale="zh-CN"))
    tools = {t.name: t for t in dialogue_graph._make_dialogue_tools(runtime)}
    result = await tools["update_brief"].ainvoke({"days": 2, "correction": "改成2天"})
    assert "已更新" in result
    assert runtime.brief.slots.days == 2
    assert "改成2天" in runtime.brief.corrections
    assert any(e["event"] == "slots" for e in runtime.events)


@pytest.mark.asyncio
async def test_fact_tool_captures_fresh_at_for_query_time_label(monkeypatch) -> None:
    """工具结果带时效时点 → 记入 runtime.fresh_at，供回答标注查询时间。"""
    from datetime import datetime, timezone

    from app.agent import qa_tools

    runtime = _make_runtime()
    tools = {t.name: t for t in dialogue_graph._make_dialogue_tools(runtime)}
    answer = qa_tools.Answer(
        text="联网结果", answer_source="web_search",
        fresh_at=datetime(2026, 12, 17, 8, 0, tzinfo=timezone.utc),
    )
    monkeypatch.setattr(
        qa_tools, "execute",
        lambda tool, args, *, db, locale: answer,
    )
    result = await tools["web_search"].ainvoke({"query": "泰国免签"})
    assert "联网结果" in result
    assert runtime.fresh_at == "2026-12-17T08:00:00+00:00"


@pytest.mark.asyncio
async def test_update_brief_records_user_confirmed_source() -> None:
    """update_brief 记录用户确认的槽位来源，供完整性判定（不重复追问）。"""
    runtime = _make_runtime(slots=SlotsIn(days=3, locale="zh-CN"))
    tools = {t.name: t for t in dialogue_graph._make_dialogue_tools(runtime)}
    await tools["update_brief"].ainvoke({"days": 2, "origin_name": "桂林"})
    assert runtime.brief.source_of.get("days") == "user"
    assert runtime.brief.source_of.get("origin") == "user"
    assert runtime.brief.slots.origin is not None


@pytest.mark.asyncio
async def test_ask_slot_emits_ask_event_and_sets_awaiting() -> None:
    runtime = _make_runtime()
    tools = {t.name: t for t in dialogue_graph._make_dialogue_tools(runtime)}
    result = await tools["ask_slot"].ainvoke({"slot": "origin", "question_key": "ask.origin"})
    assert runtime.awaiting is not None and runtime.awaiting["slot"] == "origin"
    assert any(e["event"] == "ask" for e in runtime.events)
    assert "等待用户回答" in result


# ---------------------------------------------------------------- Stage 3：灰度与链路

def test_build_controller_defaults_to_legacy_fsm(monkeypatch) -> None:
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "agent_v2", False, raising=False)
    ctrl = build_controller(_FakeDB(), _FakeConv(), {"user_id": None, "guest_id": "g"}, anon=True)
    assert isinstance(ctrl, _FsmController)


def test_build_controller_v2_when_enabled(monkeypatch) -> None:
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "agent_v2", True, raising=False)
    ctrl = build_controller(_FakeDB(), _FakeConv(), {"user_id": None, "guest_id": "g"}, anon=True)
    assert isinstance(ctrl, _V2Controller)


async def _collect(controller, input_dict):
    return [ev async for ev in controller.run(input_dict)]


@pytest.mark.asyncio
async def test_v2_budget_exhausted_falls_back_without_llm(monkeypatch) -> None:
    """预算耗尽 → 不调 LLM，规则单跳或追问出发地（不崩、不烧钱）。"""
    from app.agent import qa_tools

    monkeypatch.setattr(
        qa_tools, "execute",
        lambda tool, args, *, db, locale: qa_tools.Answer(text="全天开放", answer_source="fact_records"),
    )
    conv = _FakeConv(slots=SlotsIn(locale="zh-CN").model_dump())
    ctrl = _V2Controller(_FakeDB(), conv, {"user_id": None, "guest_id": "g"}, anon=True)
    # 预算耗尽，且不注入模型
    ctrl.runner.budget.total_timeout_s = -1.0
    events = await _collect(ctrl, {"text": "西街几点开门"})
    names = [e["event"] for e in events]
    assert set(names) <= SSE_EVENTS
    assert names[-1] == "done"
    assert "plan" not in names


@pytest.mark.asyncio
async def test_v2_text_turn_persists_confirmed_slots() -> None:
    """V2 文本轮：update_brief 确认的槽位要落库到会话（_confirmed），供后续完整性判定。"""
    conv = _FakeConv(slots=SlotsIn(locale="zh-CN", days=3).model_dump())
    ctrl = _V2Controller(_FakeDB(), conv, {"user_id": None, "guest_id": "g"}, anon=True)
    ctrl.model = _model(
        _tool_call("update_brief", {"origin_name": "桂林"}),
        AIMessage(content="好的，已记录出发地桂林。"),
    )
    events = await _collect(ctrl, {"text": "从桂林出发"})
    names = [e["event"] for e in events]
    assert set(names) <= SSE_EVENTS
    assert conv.slots["origin"] is not None
    assert "origin" in (conv.slots.get("_confirmed") or [])


@pytest.mark.asyncio
async def test_v2_fact_query_answers_without_asking_slots(monkeypatch) -> None:
    """规划外事实问法：走事实工具、带出处回答，不进槽位追问。"""
    from app.agent import qa_tools

    monkeypatch.setattr(
        qa_tools, "execute",
        lambda tool, args, *, db, locale: qa_tools.Answer(
            text="西街全天开放", citations=["西街全天可自由出入。"],
            source="阳朔县政府", answer_source="fact_records"),
    )
    conv = _FakeConv(slots=SlotsIn(locale="zh-CN").model_dump())
    ctrl = _V2Controller(_FakeDB(), conv, {"user_id": None, "guest_id": "g"}, anon=True)
    ctrl.model = _model(
        _tool_call("fact_hours", {"poi": "西街"}),
        AIMessage(content="西街是开放式街区，全天都可以去逛。"),
    )
    events = await _collect(ctrl, {"text": "西街几点开门"})
    names = [e["event"] for e in events]
    assert set(names) <= SSE_EVENTS
    assert "ask" not in names
    assert "plan" not in names
    assert "explain_delta" in names
    assert names[-1] == "done"
    assert events[-1]["data"]["awaiting_user"] is True


@pytest.mark.asyncio
async def test_v2_missing_origin_asks_and_does_not_solve(monkeypatch) -> None:
    """只说行程不给出发地：追问出发地，不得默认值、不得进入求解。"""
    conv = _FakeConv(slots=SlotsIn(locale="zh-CN", days=3).model_dump())
    ctrl = _V2Controller(_FakeDB(), conv, {"user_id": None, "guest_id": "g"}, anon=True)
    ctrl.model = _model(
        _tool_call("ask_slot", {"slot": "origin", "question_key": "ask.origin"}),
        AIMessage(content=""),
    )
    events = await _collect(ctrl, {"text": "去桂林玩3天"})
    names = [e["event"] for e in events]
    assert set(names) <= SSE_EVENTS
    assert "ask" in names
    assert "plan" not in names
    ask = next(e for e in events if e["event"] == "ask")
    assert ask["data"]["slot"] == "origin"
    assert events[-1]["event"] == "done"
    assert events[-1]["data"]["awaiting_user"] is True


@pytest.mark.asyncio
async def test_v2_correction_updates_brief_without_reasking(monkeypatch) -> None:
    """中途纠正：更新 Brief，不重复追问已确认信息。"""
    conv = _FakeConv(slots=SlotsIn(locale="zh-CN", days=3, origin=_origin()).model_dump())
    ctrl = _V2Controller(_FakeDB(), conv, {"user_id": None, "guest_id": "g"}, anon=True)
    ctrl.model = _model(
        _tool_call("update_brief", {"days": 2, "correction": "不是3天，改2天"}),
        AIMessage(content="好的，已按 2 天更新。"),
    )
    events = await _collect(ctrl, {"text": "不是3天，改2天"})
    names = [e["event"] for e in events]
    assert set(names) <= SSE_EVENTS
    assert "slots" in names
    assert conv.slots["days"] == 2
    assert "plan" not in names


@pytest.mark.asyncio
async def test_v2_golden_sse_sequence_for_fact_query(monkeypatch) -> None:
    """Stage 0 golden：固定输入 → 记录完整事件序列快照（事件名有序）。"""
    from app.agent import qa_tools

    monkeypatch.setattr(
        qa_tools, "execute",
        lambda tool, args, *, db, locale: qa_tools.Answer(text="t", answer_source=tool),
    )
    conv = _FakeConv(slots=SlotsIn(locale="zh-CN").model_dump())
    ctrl = _V2Controller(_FakeDB(), conv, {"user_id": None, "guest_id": "g"}, anon=True)
    ctrl.model = _model(
        _tool_call("fact_hours", {"poi": "西街"}),
        AIMessage(content="西街全天开放。"),
    )
    events = await _collect(ctrl, {"text": "西街几点开门"})
    names = [e["event"] for e in events]
    # golden 快照（伪流式后）：state → tool → explain_delta(正文分片 + 拉回语) → done。
    # 事件名仍只含 11 种契约；explain_delta 因分片可出现多次，用集合校验中间段。
    assert names[0] == "state" and names[1] == "tool"
    assert names[-1] == "done"
    assert set(names[2:-1]) == {"explain_delta"}


@pytest.mark.asyncio
async def test_v2_conflict_emits_single_terminal_done(monkeypatch) -> None:
    """求解无解 → 只发一个 conflict + 一个终态 done（工具不抢终态）。"""
    async def fake_plan(brief, *, db, facts=None, max_repairs=3):
        return planning.PlanOutcome(
            ok=False,
            plan=planning.PlanResult(plan={}, status="failed",
                                     conflict_options=[{"key": "less", "plan": None}]),
            validation=planning.ValidationResult(ok=False),
        )

    monkeypatch.setattr(planning, "plan", fake_plan)
    conv = _FakeConv(slots=SlotsIn(locale="zh-CN", days=2, origin=_origin()).model_dump())
    ctrl = _V2Controller(_FakeDB(), conv, {"user_id": None, "guest_id": "g"}, anon=True)
    ctrl.model = _model(
        _tool_call("submit_brief", {"slots": SlotsIn(
            days=2, origin=_origin(), locale="zh-CN").model_dump(), "ready": True}),
        AIMessage(content="暂时排不出可行行程，请选择方案。"),
    )
    events = await _collect(ctrl, {"text": "帮我排两天行程"})
    names = [e["event"] for e in events]
    assert set(names) <= SSE_EVENTS
    assert names.count("done") == 1
    assert names[-1] == "done"
    assert "conflict" in names


@pytest.mark.asyncio
async def test_v2_choice_origin_then_solves(monkeypatch) -> None:
    """选项卡选择出发地 → 写入槽位 → 求解并出 plan（确定性规划服务）。"""
    fake_poi = {"id": 7, "name_zh": "桂林", "lat": 25.27, "lng": 110.29}
    monkeypatch.setattr(dispatcher, "get_poi", lambda db, poi_id=None: fake_poi if poi_id == 7 else None)

    async def fake_plan(brief, *, db, facts=None, max_repairs=3):
        assert brief.slots.origin is not None
        return planning.PlanOutcome(
            ok=True,
            plan=planning.PlanResult(plan={"days": [{"day_index": 1, "stops": []}]}, status="validated"),
            validation=planning.ValidationResult(ok=True),
        )

    monkeypatch.setattr(planning, "plan", fake_plan)
    monkeypatch.setattr(planning, "persist_result", lambda *a, **k: 99)

    slots = SlotsIn(locale="zh-CN", days=2).model_dump()
    # 已确认全部硬必填与附加项，避免求解前被追问打断（聚焦验证"选出发地→求解"）
    slots["_confirmed"] = ["days", "party", "start_time", "destination",
                           "lodging_area", "meal_pref"]
    conv = _FakeConv(slots=slots)
    ctrl = _V2Controller(_FakeDB(), conv, {"user_id": None, "guest_id": "g"}, anon=True)

    # 第一步：选出发地 → 信息齐备，出确认卡（不直接求解）
    events1 = await _collect(ctrl, {"choice": {"slot": "origin", "value": 7}})
    names1 = [e["event"] for e in events1]
    assert set(names1) <= SSE_EVENTS
    assert "plan" not in names1
    assert "ask" in names1
    assert conv.slots["origin"]["name_zh"] == "桂林"

    # 第二步：点「就按这个生成」→ 进入确定性规划服务，出 plan
    events2 = await _collect(ctrl, {"choice": {"slot": "confirm", "value": {"__confirm__": True}}})
    names2 = [e["event"] for e in events2]
    assert set(names2) <= SSE_EVENTS
    assert "plan" in names2
    assert events2[-1]["event"] == "done"
    assert events2[-1]["data"]["awaiting_user"] is False
