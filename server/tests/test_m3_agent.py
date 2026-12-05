"""阶段2（M3 智能体）纯逻辑测试：模板、语种检测、规则抽取、FSM 事件契约。

不依赖 PG：FSM 用桩件替掉求解与 LLM 抽取。
"""
from __future__ import annotations

import os

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import pytest

from app.agent import locale as locale_mod
from app.agent.fsm import AgentFSM, extract_slots_rules
from app.agent.prompts import templates
from app.schemas.slots import SlotsIn


# ---------------- 模板 ----------------

def test_templates_have_no_hardcoded_digits() -> None:
    """CI 规则：模板文本中不得出现硬编码数字（§10.3 / M3 验收 5）。"""
    for loc in ("en", "vi-VN"):
        bad = templates.find_hardcoded_digits(loc)
        assert bad == [], f"{loc} 模板含硬编码数字: {bad}"


def test_template_render_substitutes_slots() -> None:
    text = templates.render("explain.summary", "en", days=2, stops=5)
    assert "2" in text and "5" in text


def test_template_th_falls_back_to_en() -> None:
    assert templates.render("explain.summary", "th-TH", days=1, stops=1) == \
        templates.render("explain.summary", "en", days=1, stops=1)


def test_all_template_keys_present_in_both_locales() -> None:
    en = set(templates.template_keys("en"))
    vi = set(templates.template_keys("vi-VN"))
    assert en == vi
    assert len(en) >= 30


# ---------------- 语种检测 ----------------

def test_locale_detect_thai() -> None:
    assert locale_mod.detect("ผมอยากไปหยางสั่ว")[0] == "th-TH"


def test_locale_detect_vietnamese() -> None:
    assert locale_mod.detect("Tôi muốn đi Dương Sóc")[0] == "vi-VN"


def test_locale_detect_chinese() -> None:
    assert locale_mod.detect("我想去阳朔")[0] == "zh-CN"


def test_locale_detect_english() -> None:
    assert locale_mod.detect("I want to visit Yangshuo")[0] == "en"


def test_locale_compare_actions() -> None:
    assert locale_mod.compare("en", "en", 0.9)["action"] == "none"
    assert locale_mod.compare("th-TH", "vi-VN", 0.9)["action"] == "retry_once"
    assert locale_mod.compare("th-TH", "vi-VN", 0.9, retry_budget=0)["action"] == "forced_declared"


# ---------------- 规则抽取 ----------------

def _base() -> SlotsIn:
    return SlotsIn(locale="vi-VN", start_date="2026-12-06")


def test_extract_days_and_budget_and_elders(monkeypatch) -> None:
    monkeypatch.setattr("app.agent.fsm.get_poi", lambda db, name=None, poi_id=None: None)
    slots, understood = extract_slots_rules("我两天一晚，预算三百，带老人，从桂林北站出发", _base(), None)
    assert slots.days == 2
    assert slots.budget_cny == 300.0
    assert slots.party.elders == 1
    assert understood is True


def test_extract_origin_by_poi(monkeypatch) -> None:
    fake_poi = {"id": 11, "name_zh": "桂林北站", "lat": 25.286, "lng": 110.318}
    monkeypatch.setattr("app.agent.fsm.get_poi", lambda db, name=None, poi_id=None: fake_poi if name == "桂林北站" else None)
    slots, _ = extract_slots_rules("从桂林北站出发", _base(), None)
    assert slots.origin is not None
    assert slots.origin.poi_id == 11


def test_extract_rhythm_and_diet(monkeypatch) -> None:
    monkeypatch.setattr("app.agent.fsm.get_poi", lambda db, name=None, poi_id=None: None)
    slots, _ = extract_slots_rules("特种兵行程，不吃辣", _base(), None)
    assert slots.rhythm == "intensive"
    assert "no_spicy" in slots.diet


def test_extract_no_understanding() -> None:
    slots, understood = extract_slots_rules("你好", _base(), None)
    assert understood is False


# ---------------- FSM 事件契约 ----------------

class _FakeConv:
    def __init__(self, slots=None, ask_round=0):
        self.slots = slots or {"locale": "vi-VN", "start_date": "2026-12-06"}
        self.ask_round = ask_round
        self.title = "新对话"
        self.id = 7


class _FakeItinerary:
    def __init__(self, plan):
        self.id = 42
        self.plan_json = plan
        self.locale = "vi-VN"


def _plan() -> dict:
    return {"days": [{"day_index": 1, "date": "2026-12-06", "start_time": "09:00", "end_time": "12:00",
                      "walk_minutes": 20, "cost_cny": 0, "stops": [
                          {"seq": 1, "poi_id": 1, "name_zh": "西街", "name_vi": "Phố Tây", "name_en": "West Street",
                           "arrive": "09:00", "leave": "10:00", "stay_minutes": 60, "walk_minutes": 20,
                           "travel": {"mode": "walking", "minutes": 10, "from": "origin", "from_zh": "阳朔",
                                      "to_zh": "西街", "estimated": False}, "ticket_cny": 0,
                           "citations": [], "warnings": [], "locked": False}]}]}


@pytest.mark.asyncio
async def test_fsm_full_flow_event_order(monkeypatch) -> None:
    conv = _FakeConv()
    slots = SlotsIn(days=1, origin={"name": "阳朔县城", "name_zh": "阳朔县城", "lat": 24.776, "lng": 110.494, "poi_id": 13},
                    party={"adults": 2, "elders": 0, "children": 0},
                    locale="vi-VN", start_date="2026-12-06")

    async def fake_llm(text, base, locale):
        return slots

    monkeypatch.setattr("app.agent.fsm._extract_with_llm", fake_llm)

    async def fake_solve(self, s):
        plan = _plan()
        report = {"passed": True, "verified": True, "errors": [], "warnings": [],
                  "unverified_segments": [], "reference_based_stops": []}
        return _FakeItinerary(plan), {"itinerary_id": 42, "plan": plan, "validator_report": report,
                                      "solver_stats": {"feasible": True}, "status": "validated", "warnings": []}

    monkeypatch.setattr(AgentFSM, "_solve", fake_solve)

    fsm = AgentFSM(None, conv, anon=False, user_id=1)
    events = [ev async for ev in fsm.run({"text": "我想去阳朔一天"})]
    names = [e["event"] for e in events]
    assert names[0] == "state"
    assert "slots" in names
    assert "plan" in names
    assert names[-1] == "done"
    assert events[-1]["data"]["awaiting_user"] is False
    # plan 必须在 done 之前
    assert names.index("plan") < names.index("done")
    # 状态机广播按序出现
    states = [e["data"]["state"] for e in events if e["event"] == "state"]
    assert states == ["EXTRACT", "RETRIEVE", "SOLVE", "VALIDATE", "PLAN_READY", "EXPLAIN", "PERSIST"]


@pytest.mark.asyncio
async def test_fsm_awaits_origin_when_missing(monkeypatch) -> None:
    """origin 无默认值：缺失时以 done{await:origin} 结束，不进入求解（§5.4）。"""
    conv = _FakeConv()

    async def fake_llm(text, base, locale):
        return SlotsIn(days=1, origin=None, party={"adults": 2, "elders": 0, "children": 0}, locale="vi-VN")

    monkeypatch.setattr("app.agent.fsm._extract_with_llm", fake_llm)
    fsm = AgentFSM(None, conv, anon=False, user_id=1)
    events = [ev async for ev in fsm.run({"text": "我想去阳朔一天"})]
    names = [e["event"] for e in events]
    assert "plan" not in names
    assert events[-1]["event"] == "done"
    assert events[-1]["data"]["awaiting_user"] is True
    assert events[-1]["data"]["await"] == "origin"


@pytest.mark.asyncio
async def test_fsm_asks_when_party_missing(monkeypatch) -> None:
    """非 origin 的关键槽位缺失且追问轮次 < 2 → ask 事件 + done{awaiting_user:true}。"""
    conv = _FakeConv()

    async def fake_llm(text, base, locale):
        return SlotsIn(days=2, origin={"name": "阳朔县城", "name_zh": "阳朔县城", "lat": 24.776, "lng": 110.494, "poi_id": 13},
                       locale="vi-VN")

    monkeypatch.setattr("app.agent.fsm._extract_with_llm", fake_llm)
    fsm = AgentFSM(None, conv, anon=False, user_id=1)
    events = [ev async for ev in fsm.run({"text": "我想去阳朔两天"})]
    names = [e["event"] for e in events]
    assert "ask" in names
    assert events[-1]["event"] == "done"
    assert events[-1]["data"]["awaiting_user"] is True
    assert conv.ask_round == 1


@pytest.mark.asyncio
async def test_fsm_conflict_when_infeasible(monkeypatch) -> None:
    conv = _FakeConv()
    slots = SlotsIn(days=1, origin={"name": "阳朔县城", "name_zh": "阳朔县城", "lat": 24.776, "lng": 110.494, "poi_id": 13},
                    party={"adults": 2, "elders": 0, "children": 0}, locale="vi-VN")

    async def fake_llm(text, base, locale):
        return slots

    monkeypatch.setattr("app.agent.fsm._extract_with_llm", fake_llm)

    async def fake_solve(self, s):
        return None, {"itinerary_id": None, "plan": {}, "conflict_options": [{"key": "less", "plan": {}}],
                      "validator_report": None, "warnings": []}

    monkeypatch.setattr(AgentFSM, "_solve", fake_solve)
    fsm = AgentFSM(None, conv, anon=False, user_id=1)
    events = [ev async for ev in fsm.run({"text": "两天"})]
    names = [e["event"] for e in events]
    assert "conflict" in names
    assert events[-1]["event"] == "done"
    assert events[-1]["data"]["awaiting_user"] is True
