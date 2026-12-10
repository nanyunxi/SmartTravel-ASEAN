"""智能体收口修复（任务 1-3）回归。

覆盖：
1. start_time 变成真追问（ASKABLE_EXTRA），可跳过，且**不阻塞**求解前的最后闸门
2. 冲突兜底项 plan 为 None（不再产生空行程）
3. 校验失败把具体 error code 映射成 warning
4. 求解异常不再断流，转成 SOLVER_ERROR error 事件
"""
from __future__ import annotations

import os

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import pytest  # noqa: E402

from app.agent import slot_policy  # noqa: E402
from app.agent.fsm import AgentFSM  # noqa: E402
from app.schemas.slots import SlotsIn  # noqa: E402

ORIGIN = {"name": "桂林", "name_zh": "桂林", "lat": 25.27, "lng": 110.29, "poi_id": 1}


class _Conv:
    def __init__(self, slots=None):
        self.id = 1
        self.user_id = None
        self.guest_id = "g"
        self.title = "x"
        self.ask_round = 0
        self.slots = slots or {"locale": "zh-CN"}
        self.session_generation = 1
        self.session_state_version = 1
        self.active_state = "EXTRACT"
        self.last_active_at = None


def _complete_slots(**over):
    base = {
        "locale": "zh-CN", "origin": ORIGIN, "days": 2,
        "party": {"adults": 2, "elders": 0, "children": 0},
        "start_date": "2026-12-12", "start_time": "09:00",
        "_confirmed": ["origin", "days", "party", "start_date"],
        "_assumed": [],
    }
    base.update(over)
    return base


# ---------------- 任务 1：start_time 追问 ----------------


def test_start_time_in_askable_extra_not_required() -> None:
    """start_time 是「问一次可跳过」，不能进 REQUIRED（否则老用户被卡住）。"""
    assert "start_time" in slot_policy.ASKABLE_EXTRA
    assert "start_time" not in slot_policy.REQUIRED
    assert "start_time" in slot_policy.ASSUMABLE
    assert slot_policy.DEFAULTS["start_time"] == "09:00"


def test_missing_slots_asks_start_time_after_required() -> None:
    """硬必填齐备、start_time 未确认 → 返回 start_time。"""
    slots = SlotsIn(**{k: v for k, v in _complete_slots().items() if not k.startswith("_")})
    out = slot_policy.missing_slots(slots, {"origin", "days", "party", "start_date"})
    assert out == ["start_time"]


def test_missing_slots_extra_only_after_required() -> None:
    """硬必填还缺时，不把 start_time 一起抛出来（一次只问一个）。"""
    slots = SlotsIn(locale="zh-CN", origin=ORIGIN, days=2,
                    party={"adults": 2, "elders": 0, "children": 0})
    out = slot_policy.missing_slots(slots, {"origin", "days"})
    assert out == ["party"], "硬必填未齐时不应混入附加项"
    assert "start_time" not in out


def test_missing_slots_include_extra_false_ignores_start_time() -> None:
    """求解前的最后闸门用 include_extra=False：start_time 未确认不算阻塞。"""
    slots = SlotsIn(**{k: v for k, v in _complete_slots().items() if not k.startswith("_")})
    out = slot_policy.missing_slots(
        slots, {"origin", "days", "party", "start_date"}, include_extra=False
    )
    assert out == []


def test_apply_assumption_sets_start_time_default() -> None:
    """用户点「先用默认」→ start_time 写 09:00。"""
    slots = SlotsIn(**{k: v for k, v in _complete_slots().items() if not k.startswith("_")})
    out = slot_policy.apply_assumption(slots, "start_time", today_iso="2026-12-12")
    assert out.start_time == "09:00"


@pytest.mark.asyncio
async def test_fsm_asks_start_time_then_confirms(monkeypatch) -> None:
    """硬必填齐备 → 先追问 start_time；答完才进确认卡。

    必须 mock 掉 LLM 抽取：真实模型会把 `start_time` 报进 `provided`
    （它看到 slots 里已有 09:00 就认为用户说过），从而跳过追问。
    本用例要验证的是**追问逻辑**，不该依赖模型行为。
    """
    async def _no_llm(text, base, locale):  # noqa: ANN001
        return None

    monkeypatch.setattr("app.agent.fsm._extract_with_llm", _no_llm)

    fsm = AgentFSM(None, _Conv(_complete_slots()), anon=False, user_id=None, guest_id="g")
    events = [ev async for ev in fsm.run({"text": "就这些"})]
    asks = [e for e in events if e["event"] == "ask"]
    assert asks, "应当有追问"
    assert asks[0]["data"]["slot"] == "start_time"
    # 追问不再给选项（用户要求"直接问"），但仍必须带问句 key 供前端渲染
    assert asks[0]["data"]["options"] == [], "追问不应带选项卡"
    assert asks[0]["data"]["question_key"] == "ask.start_time"


@pytest.mark.asyncio
async def test_fsm_start_time_assume_leads_to_next_extra_ask() -> None:
    """点「先用默认」→ 继续问下一个附加项（不阻塞、不跳过）。

    附加追问是逐个问的：start_time 答完后问 destination，
    全部答完（或跳过）才进确认卡。
    """
    fsm = AgentFSM(None, _Conv(_complete_slots()), anon=False, user_id=None, guest_id="g")
    events = [ev async for ev in fsm.run(
        {"choice": {"slot": "start_time", "value": {"__assume__": True}}}
    )]
    asks = [e for e in events if e["event"] == "ask"]
    assert asks, "答完 start_time 后应继续追问"
    assert asks[-1]["data"]["slot"] == "destination", "下一个应是 destination"


@pytest.mark.asyncio
async def test_fsm_start_time_concrete_value() -> None:
    """选具体时间 → 写入槽位。"""
    conv = _Conv(_complete_slots())
    fsm = AgentFSM(None, conv, anon=False, user_id=None, guest_id="g")
    [ev async for ev in fsm.run({"choice": {"slot": "start_time", "value": "08:00"}})]
    assert conv.slots["start_time"] == "08:00"


@pytest.mark.asyncio
async def test_fsm_rejects_invalid_start_time() -> None:
    """非法时间格式 → VALIDATION_ERROR，不静默接受。"""
    fsm = AgentFSM(None, _Conv(_complete_slots()), anon=False, user_id=None, guest_id="g")
    events = [ev async for ev in fsm.run({"choice": {"slot": "start_time", "value": "25:99"}})]
    assert events[0]["event"] == "error"
    assert events[0]["data"]["code"] == "VALIDATION_ERROR"


# ---------------- 任务 2①：冲突兜底不再给空 plan ----------------


def test_conflict_fallback_plan_is_none() -> None:
    """两套放宽都不可行时，兜底项 plan 必须是 None（不能是 {}）。"""
    import inspect

    from app.services import itinerary as svc

    src = inspect.getsource(svc.conflict_options)
    assert '"plan": None' in src, "兜底项 plan 应为 None，避免空 plan 被校验通过"
    assert '"plan": {}' not in src, "不应再出现空 dict 的 plan"


@pytest.mark.asyncio
async def test_conflict_choice_without_plan_emits_warning_not_empty_itinerary() -> None:
    """选中没有 plan 的方案 → NO_FEASIBLE_PLAN warning + done，不创建空行程。"""
    conv = _Conv(_complete_slots())
    fsm = AgentFSM(None, conv, anon=False, user_id=None, guest_id="g")
    events = [
        ev
        async for ev in fsm._run_conflict_choice(
            {"key": "less", "options": [{"key": "less", "plan": None, "stats": {}}]}
        )
    ]
    codes = [e["data"].get("code") for e in events if e["event"] == "warning"]
    assert "NO_FEASIBLE_PLAN" in codes
    assert not any(e["event"] == "plan" for e in events), "不得产出 plan 事件"


# ---------------- 任务 2③：求解异常不断流 ----------------


@pytest.mark.asyncio
async def test_solver_exception_becomes_error_event(monkeypatch) -> None:
    """generate_itinerary 抛非 ApiError → SOLVER_ERROR error 事件，而非断流。"""
    async def _boom(self, slots):  # noqa: ANN001
        raise RuntimeError("solver exploded")

    monkeypatch.setattr(AgentFSM, "_solve", _boom)

    fsm = AgentFSM(None, _Conv(_complete_slots()), anon=False, user_id=None, guest_id="g")
    events = [ev async for ev in fsm.run(
        {"choice": {"slot": "confirm", "value": {"__confirm__": True}}}
    )]
    errs = [e for e in events if e["event"] == "error"]
    assert errs, "必须产出 error 事件"
    assert errs[0]["data"]["code"] == "SOLVER_ERROR"
    assert events[-1]["event"] == "done", "异常后仍要正常收尾，不能断流"


# ---------------- 任务 2②：校验失败说清原因 ----------------


def test_validator_error_template_map_covers_real_codes() -> None:
    """映射表必须覆盖 checker.py 实际产出的 error code。"""
    from app.agent.fsm import _VALIDATOR_ERROR_TEMPLATE

    real_codes = {
        "WINDOW_VIOLATION", "TIME_CHAIN_BROKEN", "CITATION_BROKEN",
        "WALK_CAP_EXCEEDED", "BUDGET_EXCEEDED", "LOCK_MISSING",
    }
    missing = real_codes - set(_VALIDATOR_ERROR_TEMPLATE)
    assert not missing, f"以下校验错误码没有对应文案: {missing}"


@pytest.mark.asyncio
async def test_validator_errors_become_warnings(monkeypatch) -> None:
    """validator_report.errors 里的每一条都要变成 warning 事件。"""
    class _It:
        id = 42
        plan_json = {"days": []}
        # EXPLAIN 阶段要把行程状态传给 render_explanation，桩件必须带这个属性
        status = "failed"

    async def _fake_solve(self, slots):  # noqa: ANN001
        return _It(), {
            "itinerary_id": 42, "plan": {"days": []},
            "validator_report": {
                "passed": False, "verified": False,
                "errors": [{"code": "BUDGET_EXCEEDED", "message": "超预算"},
                           {"code": "WALK_CAP_EXCEEDED", "message": "步行超限"}],
                "warnings": [], "unverified_segments": [], "reference_based_stops": [],
            },
            "solver_stats": {"feasible": True}, "status": "failed", "warnings": [],
        }

    monkeypatch.setattr(AgentFSM, "_solve", _fake_solve)
    # 解释阶段会读 plan_json，这里用最小桩绕过
    monkeypatch.setattr("app.agent.fsm.render_explanation",
                        lambda *a, **k: {"text": "ok"})

    fsm = AgentFSM(None, _Conv(_complete_slots()), anon=False, user_id=None, guest_id="g")
    events = [ev async for ev in fsm.run(
        {"choice": {"slot": "confirm", "value": {"__confirm__": True}}}
    )]
    codes = [e["data"].get("code") for e in events if e["event"] == "warning"]
    assert "BUDGET_EXCEEDED" in codes
    assert "WALK_CAP_EXCEEDED" in codes
