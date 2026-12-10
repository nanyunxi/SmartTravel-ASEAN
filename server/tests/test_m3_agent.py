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
from tests.fsm_helpers import find_ask, run_to_confirm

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
    """用户明确说了具体站点（「从桂林北站出发」）时，按 POI 精确匹配。

    城市中心匹配优先，但「桂林北站」不是城市名（`city_origin` 返回 None），
    所以回退到 POI 名匹配——这条路径仍要保留，否则用户说站点就识别不到。
    """
    fake_poi = {"id": 11, "name_zh": "桂林北站", "lat": 25.286, "lng": 110.318}
    monkeypatch.setattr("app.agent.fsm.get_poi", lambda db, name=None, poi_id=None: fake_poi if name == "桂林北站" else None)
    slots, _ = extract_slots_rules("从桂林北站出发", _base(), None)
    assert slots.origin is not None
    assert slots.origin.poi_id == 11


def test_extract_origin_by_city_name() -> None:
    """只说城市名（「桂林」）时用城市中心作出发点（不再弹候选卡让用户点选）。"""
    slots, understood = extract_slots_rules("从桂林出发", _base(), None)
    assert understood is True
    assert slots.origin is not None
    assert "桂林" in (slots.origin.name_zh or "")
    # 城市中心不是具体 POI，poi_id 应为空
    assert slots.origin.poi_id is None
    # 城市名同时作为目的地
    assert slots.destination == ["桂林市"]


def test_extract_origin_city_only() -> None:
    """只答「桂林」两个字也要能解析（用户答追问的最短形式）。"""
    slots, understood = extract_slots_rules("桂林", _base(), None)
    assert understood is True
    assert slots.origin is not None
    assert "桂林" in (slots.origin.name_zh or "")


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
        # EXPLAIN 阶段要把行程状态传给 render_explanation，桩件必须带这个属性
        self.status = "validated"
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
    # 跳过全部附加追问（start_time / destination / lodging_area / meal_pref），
    # 本用例验证的是主链路事件顺序，不是附加追问。
    events, _asks = await run_to_confirm(fsm, "我想去阳朔一天，9点出发")
    names = [e["event"] for e in events]
    assert "slots" in names
    # 信息齐备后先出确认卡（ask slot=confirm），不直接求解
    assert find_ask(events, "confirm") is not None
    assert names[-1] == "done"
    assert events[-1]["data"]["awaiting_user"] is True
    assert events[-1]["data"]["await"] == "confirm"

    # 用户点「就按这个生成」→ 这时才真正求解
    events = [ev async for ev in fsm.run({"choice": {"slot": "confirm", "value": {"__confirm__": True}}})]
    names = [e["event"] for e in events]
    assert "plan" in names
    assert names[-1] == "done"
    assert events[-1]["data"]["awaiting_user"] is False
    # plan 必须在 done 之前
    assert names.index("plan") < names.index("done")
    # 状态机广播按序出现
    states = [e["data"]["state"] for e in events if e["event"] == "state"]
    assert states == ["RETRIEVE", "SOLVE", "VALIDATE", "PLAN_READY", "EXPLAIN", "PERSIST"]


@pytest.mark.asyncio
async def test_fsm_awaits_origin_when_missing(monkeypatch) -> None:
    """origin 无默认值：缺失时以 ask{slot:origin} 追问，不进入求解（§5.4）。

    交互改造（用户反馈"不要选项、不要一堆景点让用户选"）：
    出发地不再弹候选卡（原先会列全库最多 200 条 POI），改为**普通问句**，
    用户打字答城市名（如「桂林」），由 `slot_policy.city_origin()` 解析坐标。
    """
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
    # 改为 ask 事件追问 origin，不再发 slots + await:origin
    asks = [e for e in events if e["event"] == "ask"]
    assert asks, "缺 origin 应发 ask 追问"
    assert asks[0]["data"]["slot"] == "origin"
    assert asks[0]["data"]["options"] == [], "出发地不再给选项"


@pytest.mark.asyncio
async def test_origin_missing_does_not_emit_candidate_card(monkeypatch) -> None:
    """回归守卫：缺 origin 时**不再**发 slots 事件（候选卡已去掉）。

    用户反馈「为什么还是这么多景点让用户选择？直接去掉」——出发地原先会列出
    全库最多 200 条 POI 让用户点选。现在改为普通问句 + 城市名文字解析。
    这条测试盯住"别再把这堆候选塞回来"。
    """
    conv = _FakeConv()

    async def fake_llm(text, base, locale):
        return SlotsIn(days=2, origin=None,
                       party={"adults": 2, "elders": 1, "children": 0}, locale="vi-VN")

    monkeypatch.setattr("app.agent.fsm._extract_with_llm", fake_llm)
    fsm = AgentFSM(None, conv, anon=False, user_id=1)
    events = [ev async for ev in fsm.run({"text": "两个人带一个老人，两天"})]

    slots_events = [e for e in events if e["event"] == "slots"]
    assert len(slots_events) == 0, (
        f"缺 origin 不应再发 slots（那是候选卡的数据源），实际 {len(slots_events)} 次"
    )
    asks = [e for e in events if e["event"] == "ask"]
    assert asks and asks[0]["data"]["slot"] == "origin"
    assert asks[0]["data"]["options"] == []


@pytest.mark.asyncio
async def test_origin_missing_emits_slots_for_frontend_candidate_card(monkeypatch) -> None:
    """已废弃：出发地候选卡已去掉（用户要求"不要一堆景点让用户选"）。

    保留函数名会让读者以为这个契约还有效，所以改成显式断言"不再发 slots"，
    与新行为保持一致。真正的守卫见 `test_origin_missing_does_not_emit_candidate_card`。
    """
    conv = _FakeConv()

    async def fake_llm(text, base, locale):
        return SlotsIn(days=2, origin=None,
                       party={"adults": 2, "elders": 1, "children": 0}, locale="vi-VN")

    monkeypatch.setattr("app.agent.fsm._extract_with_llm", fake_llm)
    fsm = AgentFSM(None, conv, anon=False, user_id=1)
    events = [ev async for ev in fsm.run({"text": "两个人带一个老人，两天"})]

    slots_events = [e for e in events if e["event"] == "slots"]
    assert len(slots_events) == 0, "出发地候选卡已去掉，不应再发 slots"
    # 追问改走 ask 事件，done 仍正常收尾
    assert events[-1]["event"] == "done"
    assert events[-1]["data"]["awaiting_user"] is True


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
    # 信息齐备 → 跳过附加追问 → 停在确认卡
    first, _asks = await run_to_confirm(fsm, "两天，9点出发")
    assert find_ask(first, "confirm") is not None
    # 确认后才求解 → 无解则出冲突方案
    events = [ev async for ev in fsm.run({"choice": {"slot": "confirm", "value": {"__confirm__": True}}})]
    names = [e["event"] for e in events]
    assert "conflict" in names
    assert events[-1]["event"] == "done"
    assert events[-1]["data"]["awaiting_user"] is True
