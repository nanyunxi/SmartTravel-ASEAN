"""槽位完整性回归：增量合并、必问不设上限、默认值必须标注。

对应本次改造的四条硬要求：
1. 用户早先给的信息不能被后一轮抽取冲掉（增量合并）；
2. 缺关键信息必须追问，不能静默套默认值出报告；
3. origin 永远没有默认值；
4. 用了默认值必须能被识别出来（assumed），供界面标注。
"""
from __future__ import annotations

import os

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import pytest

from app.agent import slot_policy
from app.agent.fsm import AgentFSM
from app.schemas.slots import SlotsIn
from tests.fsm_helpers import find_ask, run_to_confirm


class _FakeConv:
    def __init__(self, slots=None, ask_round=0):
        self.id = 7
        self.user_id = 1
        self.guest_id = None
        self.title = "新对话"
        self.ask_round = ask_round
        self.slots = slots or {"locale": "vi-VN"}
        self.session_generation = 1
        self.session_state_version = 1
        self.active_state = "EXTRACT"
        self.last_active_at = None


def _origin() -> dict:
    return {"name": "阳朔县城", "name_zh": "阳朔县城", "lat": 24.776, "lng": 110.494, "poi_id": 13}


def _stub_solve(monkeypatch) -> None:
    """桩掉求解与解释：这些用例只关心槽位完整性，不关心求解结果。"""
    plan = {"days": [{"day_index": 1, "date": "2026-12-06", "start_time": "09:00",
                      "end_time": "12:00", "walk_minutes": 0, "cost_cny": 0, "stops": []}]}
    report = {"passed": True, "verified": True, "errors": [], "warnings": [],
              "unverified_segments": [], "reference_based_stops": []}

    async def fake_solve(self, s):
        class _It:
            id = 42
            plan_json = plan
            # EXPLAIN 阶段要把行程状态传给 render_explanation，桩件必须带这个属性
            status = "validated"

        return _It(), {"itinerary_id": 42, "plan": plan, "validator_report": report,
                       "solver_stats": {"feasible": True}, "status": "validated", "warnings": []}

    monkeypatch.setattr(AgentFSM, "_solve", fake_solve)
    monkeypatch.setattr("app.agent.fsm.render_explanation",
                        lambda *a, **kw: {"text": "x", "citations": []})


# ---------------- 1) 增量合并 ----------------

def test_merge_keeps_fields_not_provided_this_turn() -> None:
    """第二轮只说「预算改成 500」时，天数/出发地/同行人必须保留。"""
    base = SlotsIn(days=2, origin=_origin(), party={"adults": 2, "elders": 1, "children": 0},
                   locale="zh-CN", start_date="2026-12-06")
    # 模型只看到这一句，返回的是「这句话的槽位」（days=1、party 默认）
    extracted = SlotsIn(days=1, budget_cny=500, locale="zh-CN")

    merged = slot_policy.merge_extraction(base, extracted, {"budget_cny"}, locale="zh-CN")

    assert merged.days == 2, "天数被本轮抽取冲掉了"
    assert merged.party.elders == 1, "同行人被本轮抽取冲掉了"
    assert merged.origin is not None and merged.origin.poi_id == 13, "出发地被本轮抽取冲掉了"
    assert merged.budget_cny == 500, "本轮新给的预算没有生效"


def test_merge_accumulates_list_slots() -> None:
    """忌口/兴趣取并集：先说不吃辣、后说吃素，两条都要保留。"""
    base = SlotsIn(diet=["no_spicy"], interests=["nature"], locale="zh-CN")
    extracted = SlotsIn(diet=["vegetarian"], interests=["local_food"], locale="zh-CN")

    merged = slot_policy.merge_extraction(base, extracted, {"diet", "interests"}, locale="zh-CN")

    assert set(merged.diet) == {"no_spicy", "vegetarian"}
    assert set(merged.interests) == {"nature", "local_food"}


def test_merge_never_clears_origin_with_empty_value() -> None:
    """模型返回 origin=null 时不得把已确认的出发地抹掉。"""
    base = SlotsIn(origin=_origin(), locale="zh-CN")
    extracted = SlotsIn(origin=None, locale="zh-CN")

    merged = slot_policy.merge_extraction(base, extracted, {"origin"}, locale="zh-CN")

    assert merged.origin is not None


# ---------------- 2) 完整性判定 ----------------

def test_days_not_inferred_from_bare_digit() -> None:
    """「我们 2 个人」里的数字不能当成天数——旧实现用裸 \\d 判断，这里必须判缺失。"""
    slots = SlotsIn(origin=_origin(), locale="zh-CN")
    confirmed = slot_policy.infer_confirmed(slots, "我们2个人从阳朔县城出发")

    assert "days" not in confirmed
    missing = slot_policy.missing_slots(slots, confirmed)
    assert missing == ["days"], f"应当追问天数，实际 {missing}"


def test_party_solo_is_recognized_as_provided() -> None:
    """「我一个人去」是明确的同行人构成，不能因为等于默认值就被当成缺失。

    `include_extra=False`：本用例验证的是**硬必填**判定，
    附加追问项（start_time）由 test_start_time_is_asked_once 单独覆盖。
    """
    slots = SlotsIn(days=2, origin=_origin(), locale="zh-CN")
    confirmed = slot_policy.infer_confirmed(slots, "我一个人去，两天，从阳朔县城出发")

    assert "party" in confirmed
    assert slot_policy.missing_slots(slots, confirmed, include_extra=False) == []


def test_missing_lists_required_slots_in_ask_order() -> None:
    slots = SlotsIn(locale="zh-CN")
    missing = slot_policy.missing_slots(slots, set())
    assert missing == ["origin", "days", "party"]


def test_anon_days_not_asked() -> None:
    """匿名会话天数固定为 2，不追问天数（附加项另测）。"""
    slots = SlotsIn(origin=_origin(), locale="zh-CN")
    missing = slot_policy.missing_slots(slots, {"party"}, anon=True, include_extra=False)
    assert missing == []


def test_budget_and_date_do_not_block_generation() -> None:
    """预算/日期缺失不阻塞生成（可回退），但必须被标为 assumed。"""
    slots = SlotsIn(days=2, origin=_origin(), party={"adults": 2, "elders": 0, "children": 0},
                    locale="zh-CN")
    confirmed = {"origin", "days", "party"}

    assert slot_policy.missing_slots(slots, confirmed, include_extra=False) == []
    assumed = slot_policy.assumed_slots(slots, confirmed)
    assert "budget_cny" in assumed
    assert "start_date" in assumed


# ---------------- 3) origin 无默认 ----------------

def test_origin_cannot_be_assumed() -> None:
    with pytest.raises(ValueError):
        slot_policy.apply_assumption(SlotsIn(locale="zh-CN"), "origin", today_iso="2026-12-09")


def test_apply_assumption_fills_defaults() -> None:
    slots = slot_policy.apply_assumption(SlotsIn(locale="zh-CN"), "days", today_iso="2026-12-09")
    assert slots.days == 1

    slots = slot_policy.apply_assumption(slots, "start_date", today_iso="2026-12-09")
    assert slots.start_date == "2026-12-09"


def test_rule_extract_budget_with_verb() -> None:
    """「预算改成 500」这类改口说法必须能抽到（旧正则要求数字紧跟「预算」）。"""
    from app.agent.fsm import extract_slots_rules

    base = SlotsIn(locale="zh-CN")
    for text in ("预算改成 500", "预算调整到800", "预算降到300", "budget 1000"):
        slots, _ = extract_slots_rules(text, base, None)
        assert slots.budget_cny is not None, f"{text!r} 未抽出预算"


def test_rule_extract_does_not_guess_origin() -> None:
    """规则兜底不得为 origin 编造默认值（设计文档 §5.4 明令禁止）。"""
    from app.agent.fsm import extract_slots_rules

    slots, _ = extract_slots_rules("我想去阳朔玩两天", SlotsIn(locale="zh-CN"), None)
    assert slots.origin is None, "origin 被规则兜底猜出来了"


# ---------------- 4) FSM 行为 ----------------

@pytest.mark.asyncio
async def test_fsm_keeps_asking_beyond_two_rounds(monkeypatch) -> None:
    """缺关键信息时第 3 轮仍然追问——旧实现 2 轮后静默套默认值出报告。"""
    conv = _FakeConv(ask_round=2)  # 已经问过两轮

    async def fake_llm(text, base, locale):
        return SlotsIn(origin=_origin(), locale="vi-VN")  # 只给出发地，天数/同行人仍缺

    monkeypatch.setattr("app.agent.fsm._extract_with_llm", fake_llm)

    fsm = AgentFSM(None, conv, anon=False, user_id=1)
    events = [ev async for ev in fsm.run({"text": "阳朔"})]
    names = [e["event"] for e in events]

    assert "ask" in names, "超过 2 轮后仍在缺信息，必须继续追问"
    assert "plan" not in names, "缺信息时绝不能出报告"
    assert events[-1]["data"]["awaiting_user"] is True


@pytest.mark.asyncio
async def test_fsm_emits_assumed_marker(monkeypatch) -> None:
    """非必填项缺失时，slots 事件要带 assumed 供前端标注「按默认假设生成」。"""
    conv = _FakeConv()

    async def fake_llm(text, base, locale):
        return SlotsIn(days=2, origin=_origin(), party={"adults": 2, "elders": 0, "children": 0},
                       locale="vi-VN")

    monkeypatch.setattr("app.agent.fsm._extract_with_llm", fake_llm)
    _stub_solve(monkeypatch)

    fsm = AgentFSM(None, conv, anon=False, user_id=1)
    # 硬必填齐备后逐个追问附加项（start_time / destination / lodging_area / meal_pref），
    # 本用例验证 assumed 标注，先把它们全部跳过。
    first, _asks = await run_to_confirm(fsm, "两个人两天从阳朔县城出发")
    assert find_ask(first, "confirm") is not None, "跳过附加项后应到确认卡"
    events = first
    slots_ev = next(e for e in events if e["event"] == "slots")

    assert "assumed" in slots_ev["data"]
    assert "budget_cny" in slots_ev["data"]["assumed"]


@pytest.mark.asyncio
async def test_fsm_rejects_assume_for_origin(monkeypatch) -> None:
    """客户端对 origin 传「用默认值」必须被拒（设计文档：origin 禁止默认）。"""
    fsm = AgentFSM(None, _FakeConv(), anon=False, user_id=1)
    events = [e async for e in fsm._apply_choice_and_continue(
        {"slot": "origin", "value": {"__assume__": True}}
    )]
    assert events[0]["event"] == "error"
    assert events[0]["data"]["code"] == "VALIDATION_ERROR"


@pytest.mark.asyncio
async def test_fsm_choice_marks_slot_confirmed(monkeypatch) -> None:
    """选项卡作答后该槽位记为已确认，不再重复追问。

    本次交互改造后，三项齐备不会直接求解，而是先出确认卡；确认后才交付并
    触发 `_reset_task_state`（写入 `_last_task` 快照）。
    """
    conv = _FakeConv(slots={"locale": "vi-VN", "origin": _origin(),
                            "party": {"adults": 2, "elders": 0, "children": 0},
                            "_confirmed": ["origin", "party"]})
    _stub_solve(monkeypatch)
    fsm = AgentFSM(None, conv, anon=False, user_id=1)
    events = [e async for e in fsm._apply_choice_and_continue({"slot": "days", "value": 2})]

    assert conv.slots["days"] == 2
    # 三项齐备 → 不再追问**硬必填**；但会继续追问附加项（start_time 等），这是预期
    from app.agent import slot_policy
    hard = [e for e in events if e["event"] == "ask"
            and e["data"].get("slot") not in set(slot_policy.ASKABLE_EXTRA) | {"confirm"}]
    assert not hard, f"硬必填齐备后不应再问缺失槽位，实际 {[e['data']['slot'] for e in hard]}"

    # 跳过附加项后应到确认卡
    extra = set(slot_policy.ASKABLE_EXTRA)
    for _ in range(len(extra) + 1):
        ask = next((e for e in events if e["event"] == "ask"), None)
        if ask is None or ask["data"].get("slot") not in extra:
            break
        events = [e async for e in fsm._apply_choice_and_continue(
            {"slot": ask["data"]["slot"], "value": {"__assume__": True}}
        )]
    assert any(e["event"] == "ask" and e["data"].get("slot") == "confirm" for e in events)

    # 用户确认 → 交付完成 → 确认标记清空，本轮快照留在 _last_task
    [e async for e in fsm._apply_choice_and_continue(
        {"slot": "confirm", "value": {"__confirm__": True}}
    )]
    snapshot = conv.slots["_last_task"]["confirmed"]
    # 三个硬必填必须都在；附加项（start_time/destination/...）跳过后也会被记入，
    # 这里只断言硬必填子集，避免把断言写死成"恰好三项"。
    assert {"days", "origin", "party"} <= set(snapshot), snapshot


def test_reset_task_state_clears_confirmation() -> None:
    """一轮行程交付后清空确认标记，下一次需求重新完整收集。"""
    conv = _FakeConv(slots={"locale": "vi-VN", "_confirmed": ["days", "origin"],
                            "_assumed": ["budget_cny"]})
    fsm = AgentFSM(None, conv, anon=False, user_id=1)
    fsm._reset_task_state()

    assert conv.slots["_confirmed"] == []
    assert conv.slots["_assumed"] == []
    # 本轮快照保留，供诊断「这版行程基于哪些确认信息」
    assert conv.slots["_last_task"]["confirmed"] == ["days", "origin"]
    assert conv.slots["_last_task"]["assumed"] == ["budget_cny"]
    assert conv.ask_round == 0
