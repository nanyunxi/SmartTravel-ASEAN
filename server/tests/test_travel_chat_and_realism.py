"""智能对话与可执行行程的回归（本轮改造）。

覆盖三条用户可见约束：
1. 「需要带羽绒服吗」这类旅行常识问题要能对话回答，而不是掉进槽位抽取反复追问；
2. 「你好」要回成普通助手气泡（与开场问候同一文案），不再用澄清气泡；
3. 行程必须在午/晚餐窗留出用餐时间、景点之间留交通缓冲，时刻可执行。
"""
from __future__ import annotations

import os

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
os.environ.setdefault("REDIS_URL", "redis://127.0.0.1:1/0")

import pytest  # noqa: E402

from app.agent import chat_qa  # noqa: E402
from app.agent.fsm import AgentFSM  # noqa: E402
from app.agent.intent_router import IntentRouter  # noqa: E402
from app.agent.prompts import templates  # noqa: E402
from app.solver.model import PoiInput, SolveRequest, solve  # noqa: E402
from app.solver.params import PARAMS, to_min  # noqa: E402
from app.validator.checker import validate  # noqa: E402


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


# ---------------- 1. 意图：旅行常识不能再掉进槽位抽取 ----------------

@pytest.mark.parametrize("text", [
    "需要带羽绒服吗",
    "那边穿什么合适",
    "几月份去最好",
    "第一次去要注意什么",
])
def test_travel_common_sense_classified_as_travel_chat(text: str) -> None:
    intent = IntentRouter().resolve(text)
    assert intent.intent == "general_chat"
    assert intent.payload.get("kind") == "travel_chat", f"{text} 应走对话轨"


def test_numeric_planning_input_still_goes_to_slots() -> None:
    """带数值型规划字段的句子不能被闲聊吃掉（「2 个人要带什么」仍是需求输入）。"""
    intent = IntentRouter().resolve("2 个人去桂林要带什么")
    assert intent.payload.get("kind") != "travel_chat"


# ---------------- 2. 对话回答与问候气泡 ----------------

@pytest.mark.asyncio
async def test_travel_chat_answers_without_touching_slots(monkeypatch) -> None:
    async def fake_answer(text, **kwargs):
        return "12 月的桂林早晚偏冷，带一件轻薄羽绒服就够了。", None

    monkeypatch.setattr(chat_qa, "answer_travel_question", fake_answer)

    conv = _Conv({"locale": "zh-CN", "destination": ["桂林"]})
    fsm = AgentFSM(None, conv, anon=False, user_id=1)
    events = [ev async for ev in fsm.run({"text": "需要带羽绒服吗"})]

    # 伪流式分片：拼接后校验完整回答（Task 2 验收口径）。
    joined = "".join(e["data"]["text"] for e in events if e["event"] == "explain_delta")
    assert "羽绒服" in joined, "必须真的回答问题"
    assert not any(e["event"] == "ask" for e in events), "对话轨不该再发追问卡"
    assert not any(e["event"] == "warning" for e in events), "闲聊不该弹「理解可能不准」"
    done = next(e for e in events if e["event"] == "done")
    assert done["data"]["answer_source"] == "llm_chat"
    assert conv.slots == {"locale": "zh-CN", "destination": ["桂林"]}, "不写槽位"
    assert conv.ask_round == 0


@pytest.mark.asyncio
async def test_travel_chat_falls_back_when_llm_fails(monkeypatch) -> None:
    async def fake_answer(text, **kwargs):
        return None

    monkeypatch.setattr(chat_qa, "answer_travel_question", fake_answer)

    fsm = AgentFSM(None, _Conv({"locale": "zh-CN"}), anon=False, user_id=1)
    events = [ev async for ev in fsm.run({"text": "那边要带伞吗"})]
    # 伪流式分片：拼接后校验完整兜底回答（Task 2 验收口径）。
    joined = "".join(e["data"]["text"] for e in events if e["event"] == "explain_delta")
    assert joined and "天气" in joined, "LLM 失败要有可用的兜底回答"


@pytest.mark.asyncio
async def test_greeting_uses_normal_bubble_text() -> None:
    fsm = AgentFSM(None, _Conv({"locale": "zh-CN"}), anon=False, user_id=1)
    events = [ev async for ev in fsm.run({"text": "你好"})]

    texts = [e["data"]["text"] for e in events if e["event"] == "explain_delta"]
    assert texts == [templates.render("chat.greeting", "zh-CN")], "问候要用普通助手气泡"
    done = next(e for e in events if e["event"] == "done")
    assert not done["data"].get("clarification"), "问候不再走澄清气泡"
    assert done["data"]["awaiting_user"] is True


# ---------------- 3. 行程可执行性：用餐时段 + 交通缓冲 ----------------

def _poi(pid: int, *, stay: int = 90, open_min: int = 510, cutoff: int = 990) -> PoiInput:
    # 同城相邻点位（约 220m），避免把"城市间长途"混进可执行性断言
    return PoiInput(
        id=pid, name_zh=f"景点{pid}", lat=24.770 + pid * 0.002, lng=110.490 + pid * 0.002,
        stay_minutes=stay, walk_intensity=2, category="scenic",
        open_min=open_min, close_min=min(cutoff + 60, 1080), entry_cutoff_min=cutoff,
    )


def _slots(days: int) -> dict:
    return {
        "days": days, "party": {"adults": 2, "elders": 0, "children": 0},
        "rhythm": "relaxed", "budget_cny": None, "strength": None,
        "start_date": "2026-12-12", "start_time": "09:00",
    }


def _assert_day_timeline(day: dict) -> None:
    stops = day["stops"]
    cursor = to_min(day["start_time"])
    for stop in stops:
        travel = stop.get("travel") or {}
        arrive = to_min(stop["arrive"])
        # 时刻必须首尾相接：上一站离开 + 车程 + 缓冲 + 等待 = 到站
        expected = cursor + int(travel.get("minutes") or 0) \
            + int(travel.get("buffer_minutes") or 0) + int(travel.get("wait_minutes") or 0)
        assert abs(expected - arrive) <= 1, f"链路断裂：{stop}"
        cursor = to_min(stop["leave"])


def test_single_day_plan_reserves_meals_and_transit_buffer() -> None:
    req = SolveRequest(
        days=1, start_date="2026-12-12", start_time="09:00", rhythm="relaxed",
        origin_name="桂林市区", origin_lat=24.770, origin_lng=110.490, origin_city="桂林市",
        party_adults=2,
    )
    pois = [_poi(i) for i in range(1, 4)]
    out = solve(req, pois)
    assert out.feasible is True
    day = out.plan["days"][0]
    _assert_day_timeline(day)

    meals = [s for s in day["stops"] if s.get("category") == "meal"]
    assert meals, "跨过饭点的行程必须显式留出用餐时间"
    lunch = next((m for m in meals if m["meal_key"] == "lunch"), None)
    assert lunch is not None, "09:00 出发的一整天必须留午饭"
    assert to_min("11:30") <= to_min(lunch["arrive"]) <= to_min("13:30")

    scenic = [s for s in day["stops"] if s["category"] == "scenic"]
    assert scenic, "不能只剩用餐占位"
    for stop in scenic:
        assert stop["travel"]["buffer_minutes"] == PARAMS.leg_buffer_min, "每段都要留交通缓冲"
    # 不是「9 点整队、每站 1 小时连轴转」：第一站到站时间晚于出发时间
    assert to_min(scenic[0]["arrive"]) > to_min(day["start_time"])

    report = validate(out.plan, _slots(1), {}, {})
    errors = [e for e in report["errors"] if e["code"] in ("TIME_CHAIN_BROKEN", "EMPTY_DAY", "EMPTY_PLAN")]
    assert not errors, errors
    assert not [w for w in report["warnings"] if w["code"] == "MEAL_UNCOVERED"], "已留用餐时间就不该报未覆盖"


def test_multi_day_plan_is_executable_and_ends_before_night() -> None:
    req = SolveRequest(
        days=2, start_date="2026-12-12", start_time="09:00", rhythm="relaxed",
        origin_name="桂林市区", origin_lat=24.770, origin_lng=110.490, origin_city="桂林市",
        party_adults=2,
    )
    pois = [_poi(i) for i in range(1, 7)]
    out = solve(req, pois)
    assert out.feasible is True
    assert len(out.plan["days"]) == 2
    for day in out.plan["days"]:
        if not day["stops"]:
            continue
        _assert_day_timeline(day)
        assert to_min(day["end_time"]) <= to_min(PARAMS.day_end)
        # 行程跨进午饭时段（11:30 之后才结束）就必须留出午餐；半天行程不需要
        if to_min(day["end_time"]) > to_min("11:30"):
            assert any(s.get("meal_key") == "lunch" for s in day["stops"]), day

    report = validate(out.plan, _slots(2), {}, {})
    assert not [e for e in report["errors"] if e["code"] == "TIME_CHAIN_BROKEN"]
    assert not [w for w in report["warnings"] if w["code"] == "MEAL_UNCOVERED"]
    assert report["stop_count"] >= 4
