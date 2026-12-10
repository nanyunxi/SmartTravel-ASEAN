"""自由文本理解回归（用户实测问题 2：「必须固定格式/固定选项才懂」）。

守两件事：

1. **clarify 是最后手段**：用户已经说了具体字段（天数 / 人数 / 预算 / 时间 /
   用餐 / 住宿 / 偏好）时，对象决策不许用固定澄清文案挡住他，必须放行给下游抽取。
   反例（实测）：「带老人去阳朔两天，预算三百」被回「请先告诉我先去哪个」。
2. **不要把「说清了」的句子判成「说不清」**：出发地+目的地、多目的地都不澄清。
"""
from __future__ import annotations

import os

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import pytest  # noqa: E402

from app.agent import slot_policy  # noqa: E402
from app.agent.fsm import AgentFSM  # noqa: E402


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


async def _no_llm(text, base, locale):  # noqa: ANN001, ARG001
    return None


# ---------------- 1. 字段信号判据 ----------------


@pytest.mark.parametrize("text", [
    "带老人去阳朔两天",
    "预算三百，去阳朔",
    "早上出发去阳朔",
    "想去阳朔吃本地菜",
    "住方便点，去阳朔",
    "2 个人去阳朔",
    "想漂流，去阳朔",
    "¥500 去阳朔",
])
def test_slot_signal_detected(text) -> None:
    assert slot_policy.has_any_slot_signal(text) is True, f"{text} 应判为已带字段信号"


@pytest.mark.parametrize("text", [
    "不要桂林",
    "桂林、阳朔",
    "如果去桂林呢",
    "",
    "   ",
])
def test_no_slot_signal(text) -> None:
    """纯对象表达（没有具体字段）不触发放行——这类才该由对象决策处理。"""
    assert slot_policy.has_any_slot_signal(text) is False


# ---------------- 2. 端到端：带字段信号不澄清 ----------------


@pytest.mark.asyncio
async def test_free_text_with_fields_does_not_clarify(monkeypatch) -> None:
    """「带老人去阳朔两天，预算三百」不应走固定澄清（任务 2.3）。"""
    monkeypatch.setattr("app.agent.fsm._extract_with_llm", _no_llm)
    conv = _Conv()
    fsm = AgentFSM(None, conv, anon=False, user_id=None, guest_id="g")
    events = [ev async for ev in fsm.run({"text": "带老人去阳朔两天，预算三百"})]

    dones = [e["data"] for e in events if e["event"] == "done"]
    assert not any(d.get("clarification") for d in dones), (
        "用户已经把需求说清楚，不该回固定澄清"
    )
    # 目的地已落地（阳朔 → 桂林市），不是空的
    assert conv.slots.get("destination") == ["桂林市"]
    assert conv.slots.get("days") == 2


@pytest.mark.asyncio
async def test_pure_denial_still_clarifies(monkeypatch) -> None:
    """「不要桂林」没有任何具体字段 → 仍走固定澄清（不把澄清彻底废掉）。"""
    monkeypatch.setattr("app.agent.fsm._extract_with_llm", _no_llm)
    fsm = AgentFSM(None, _Conv(), anon=False, user_id=None, guest_id="g")
    events = [ev async for ev in fsm.run({"text": "不要桂林"})]
    dones = [e["data"] for e in events if e["event"] == "done"]
    assert any(d.get("clarification") for d in dones)


@pytest.mark.asyncio
async def test_origin_and_destination_written_together(monkeypatch) -> None:
    """「从桂林出发去阳朔」：出发地与目的地一次落地，不再澄清（任务 2.1）。"""
    monkeypatch.setattr("app.agent.fsm._extract_with_llm", _no_llm)
    conv = _Conv()
    fsm = AgentFSM(None, conv, anon=False, user_id=None, guest_id="g")
    events = [ev async for ev in fsm.run({"text": "从桂林出发去阳朔玩两天"})]

    dones = [e["data"] for e in events if e["event"] == "done"]
    assert not any(d.get("clarification") for d in dones)
    assert conv.slots.get("destination") == ["桂林市"]
    origin = conv.slots.get("origin") or {}
    assert origin.get("lat") and origin.get("lng"), "出发地没写进 slots.origin"
    assert conv.slots.get("days") == 2


@pytest.mark.asyncio
async def test_multi_destination_written_as_list(monkeypatch) -> None:
    """「桂林和阳朔都想去」→ destination 两个城市，且不澄清（任务 2.2）。"""
    monkeypatch.setattr("app.agent.fsm._extract_with_llm", _no_llm)
    conv = _Conv()
    fsm = AgentFSM(None, conv, anon=False, user_id=None, guest_id="g")
    events = [ev async for ev in fsm.run({"text": "桂林和阳朔都想去"})]

    dones = [e["data"] for e in events if e["event"] == "done"]
    assert not any(d.get("clarification") for d in dones)
    # 阳朔归一到桂林市后去重：同一地级市只出现一次
    assert conv.slots.get("destination") == ["桂林市"]
    assert conv.slots.get("max_cities") == 1


# ---------------- 3. 口语时间 / 同行人（真机实测暴露的两处「听不懂」） ----------------


@pytest.mark.parametrize("text,expect", [
    ("每天早上九点出发", (9, 0)),
    ("九点半出发", (9, 30)),
    ("下午三点出发", (15, 0)),
    ("晚上8点", (20, 0)),
    ("十点", (10, 0)),
    ("9点15分", (9, 15)),
])
def test_chinese_numeral_hour_parsed(text, expect) -> None:
    """「九点」是汉字不是数字——旧实现只认阿拉伯数字，于是再问一遍「几点出发」。"""
    from app.agent.fsm import _extract_hour

    assert _extract_hour(text) == expect


def test_chinese_numeral_hour_counts_as_provided() -> None:
    """汉字时刻也算「用户说过 start_time」，不应再追问（mentions_time 判据）。"""
    assert slot_policy.mentions_time("每天早上九点出发") is True
    assert slot_policy.mentions_time("随便") is False


def test_parents_count_as_two_elders() -> None:
    """「带父母」是两位老人（此前算 1 位，用户看到「老人 1 位」会认为没听懂）。"""
    from app.agent.fsm import extract_slots_rules
    from app.schemas.slots import SlotsIn

    slots, _u = extract_slots_rules("带爸妈和一个六岁小孩去阳朔", SlotsIn(locale="zh-CN"), None)
    assert slots.party.elders == 2
    assert slots.party.children == 1


def test_rules_end_to_end_keeps_explicit_time() -> None:
    """规则链路：说了「九点出发」→ start_time=09:00 且不再追问。"""
    from app.agent.fsm import extract_slots_rules
    from app.schemas.slots import SlotsIn

    slots, _u = extract_slots_rules("带爸妈去阳朔，每天早上九点出发", SlotsIn(locale="zh-CN"), None)
    assert slots.start_time == "09:00"


def test_cities_in_text_normalises_place_names() -> None:
    """「到桂林玩三天」里的城市必须被认出来（兜底写 destination 的依据）。"""
    from app.agent.trip_object_decision import cities_in_text

    assert cities_in_text("到桂林玩三天") == ["桂林市"]
    assert cities_in_text("住阳朔西街附近") == ["桂林市"]
    assert cities_in_text("去火星") == []


@pytest.mark.asyncio
async def test_does_not_ask_destination_when_city_already_named(monkeypatch) -> None:
    """抽取层漏报 destination 时，也不许回头问「想去哪个城市」。

    真机实测：用户说「十月二号到桂林玩三天，住在阳朔西街附近」，
    下一句被问「你想去哪个城市?」——问的是用户刚说过的话。
    成因：对象决策判成 lodging 只写 lodging_area，LLM 又没报 destination。
    """
    monkeypatch.setattr("app.agent.fsm._extract_with_llm", _no_llm)

    async def _drop_everything(self, text, base, locale):  # noqa: ANN001, ARG001
        return None, set()

    monkeypatch.setattr(AgentFSM, "_extract", _drop_everything)
    conv = _Conv()
    fsm = AgentFSM(None, conv, anon=False, user_id=None, guest_id="g")
    events = [ev async for ev in fsm.run({"text": "到桂林玩三天，住在阳朔西街附近"})]

    asked = [e["data"].get("slot") for e in events if e["event"] == "ask"]
    assert "destination" not in asked, f"又问了用户已经说过的目的地：{asked}"
    assert conv.slots.get("destination") == ["桂林市"]
