"""追问直问 + 快路径提速的回归（本轮两项用户反馈）。

1. **不要给选项，直接问**：`_ask_payload` 返回空 options，但保留 question_key。
   例外：origin 仍走候选卡（地图点位选择器），确认卡仍有两个选项（二选一决策）。
2. **回复太慢**：LLM 抽取实测 10-13 秒/次（glm-4-flash + 7k 字符 prompt），
   而规则抽取 <1ms。用户答追问（「两天」「2个大人」）和首轮短需求
   （「从桂林出发去阳朔玩两天，2个大人」）都应走规则快路径。

顺带修的两个真 bug：
3. `infer_confirmed` 曾把「文本提到『从…出发』」当成「origin 已提供」，
   即使规则抽取没解析出坐标（slots.origin is None）→ 不追问 → 求解时报
   「请先选择出发地」。判据必须是「有值」而不是「提到过」。
4. `get_poi(name=)` 的 `ilike('%桂林%').first()` 会把「从桂林出发」匹到
   「桂林市兴安县红军长征突破湘江烈士纪念碑园景区」——出发地错到具体景区。
"""
from __future__ import annotations

import os

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import pytest  # noqa: E402

from app.agent import slot_policy  # noqa: E402
from app.agent.fsm import (  # noqa: E402
    _FASTPATH_FIRST_MAX_CHARS,
    _FASTPATH_MAX_CHARS,
    AgentFSM,
    _looks_like_slot_answer,
    extract_slots_rules,
)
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


# ---------------- 1. 追问不给选项 ----------------


@pytest.mark.parametrize("slot", [
    "days", "party", "start_time", "budget_cny",
    "destination", "lodging_area", "meal_pref",
])
def test_ask_payload_has_no_options(slot) -> None:
    """所有追问项都不再给选项卡（用户要求"直接问"）。"""
    fsm = AgentFSM(None, _Conv(), anon=False, user_id=None, guest_id="g")
    payload = fsm._ask_payload(slot)
    assert payload["slot"] == slot
    assert payload["options"] == [], f"{slot} 不应带选项卡"
    assert payload["question_key"] == f"ask.{slot}"


def test_confirm_card_keeps_options() -> None:
    """确认卡是二选一决策，选项本身就是答案，必须保留。"""
    fsm = AgentFSM(None, _Conv(), anon=False, user_id=None, guest_id="g")
    payload = fsm._confirm_ask_payload()
    keys = [o["label_key"] for o in payload["options"]]
    assert "ask.confirm.opt.generate" in keys
    assert "ask.confirm.opt.add" in keys


@pytest.mark.asyncio
async def test_ask_event_has_empty_options(monkeypatch) -> None:
    """端到端：ask 事件里的 options 必须是空数组。"""
    async def _no_llm(text, base, locale):  # noqa: ANN001
        return None

    monkeypatch.setattr("app.agent.fsm._extract_with_llm", _no_llm)
    fsm = AgentFSM(None, _Conv(_complete_slots()), anon=False, user_id=None, guest_id="g")
    events = [ev async for ev in fsm.run({"text": "就这些"})]
    asks = [e for e in events if e["event"] == "ask"]
    assert asks
    assert asks[0]["data"]["options"] == []


# ---------------- 2. 快路径判据 ----------------


@pytest.mark.parametrize("text,pending,expect", [
    ("两天", "days", True),
    ("2个大人", "party", True),
    ("早上9点", "start_time", True),
    ("阳朔县", "lodging_area", True),
    ("想吃本地菜", "meal_pref", True),
    # 首轮短需求也走快路径
    ("从桂林出发去阳朔玩两天，2个大人", None, True),
    # 改需求信号 → 必须走 LLM
    ("还有预算3000", "start_time", False),
    ("另外加一个人", "party", False),
    ("改成三天", "days", False),
    # 太长 → 走 LLM
    ("a" * (_FASTPATH_FIRST_MAX_CHARS + 1), None, False),
    # 空
    ("", "days", False),
    ("   ", "days", False),
])
def test_fastpath_predicate(text, pending, expect) -> None:
    assert _looks_like_slot_answer(text, pending) is expect


def test_fastpath_limits() -> None:
    """答追问与首轮的字数上限应分别生效。"""
    assert _FASTPATH_MAX_CHARS < _FASTPATH_FIRST_MAX_CHARS
    mid = "x" * (_FASTPATH_MAX_CHARS + 1)
    # 作为追问答案太长 → 不走快路径；作为首轮仍可
    assert _looks_like_slot_answer(mid, "days") is False
    assert _looks_like_slot_answer(mid, None) is True


# ---------------- 3. origin 确认必须以「有值」为准 ----------------


def test_origin_confirmed_only_when_value_present() -> None:
    """文本提到「从…出发」但没解析出坐标时，不得标记 origin 已提供。

    这是真 bug：标记了就不追问，用户一路走到确认卡、点生成才收到
    「请先选择出发地」，白等十几秒还看到报错。
    """
    base = SlotsIn(locale="zh-CN")
    slots = base.model_copy(deep=True)  # origin 仍为 None
    confirmed = slot_policy.infer_confirmed(slots, "从桂林出发去阳朔玩两天", base=base)
    assert "origin" not in confirmed, "没有坐标就不能算已提供"
    assert "origin" in slot_policy.missing_slots(slots, confirmed, include_extra=False)


def test_origin_confirmed_when_value_present() -> None:
    """有坐标时正常标记已提供。"""
    from app.schemas.slots import OriginIn

    base = SlotsIn(locale="zh-CN")
    slots = base.model_copy(deep=True).model_copy(update={
        "origin": OriginIn(name="桂林", name_zh="桂林", lat=25.27, lng=110.29, poi_id=1)
    })
    confirmed = slot_policy.infer_confirmed(slots, "从桂林出发", base=base)
    assert "origin" in confirmed


# ---------------- 4. 规则抽取补齐的字段 ----------------


@pytest.mark.parametrize("text,expect_adults", [
    ("2个大人", 2),
    ("4个大人", 4),
    ("3位成人", 3),
    ("两个人", 2),
    ("一个人", 1),
])
def test_rule_extracts_adult_count(text, expect_adults) -> None:
    """「N 个大人」这类通用量词要能解析（此前只认「两个人」）。"""
    slots, _u = extract_slots_rules(text, SlotsIn(locale="zh-CN"), None)
    assert slots.party.adults == expect_adults


@pytest.mark.parametrize("text,expect", [
    ("桂林市", ["桂林市"]),
    ("南宁", ["南宁市"]),
    ("阳朔", []),  # 不是城市，不该被当成目的地
])
def test_rule_extracts_destination(text, expect) -> None:
    """目的地：只认 CITY_CHOICES 里的城市。"""
    slots, _u = extract_slots_rules(text, SlotsIn(locale="zh-CN"), None)
    assert slots.destination == expect


@pytest.mark.parametrize("text,expect", [
    ("阳朔县", "阳朔县"),
    ("阳朔", "阳朔县"),
    ("桂林市区", "桂林市区"),
    ("兴坪", "兴坪镇"),
])
def test_rule_extracts_lodging_area(text, expect) -> None:
    """住宿区域：支持双向包含（「阳朔」↔「阳朔县」）。"""
    slots, _u = extract_slots_rules(text, SlotsIn(locale="zh-CN"), None)
    assert slots.lodging_area == expect


@pytest.mark.parametrize("text,expect", [
    ("想吃本地菜", ["local"]),
    ("清淡一点", ["light"]),
    ("带孩子", ["kids_friendly"]),
    ("不想排队", ["quick"]),
])
def test_rule_extracts_meal_pref(text, expect) -> None:
    """用餐偏好：自然语言映射到合法枚举。"""
    slots, _u = extract_slots_rules(text, SlotsIn(locale="zh-CN"), None)
    assert slots.meal_pref == expect


def test_meal_pref_confirm_when_value_present() -> None:
    """有值时算已提供，不再追问。"""
    base = SlotsIn(locale="zh-CN")
    slots = base.model_copy(deep=True).model_copy(update={"meal_pref": ["local"]})
    confirmed = slot_policy.infer_confirmed(slots, "想吃本地菜", base=base)
    assert "meal_pref" in confirmed


# ---------------- 5. get_poi 名称匹配不再乱猜 ----------------


def test_pick_best_name_match_rejects_fuzzy() -> None:
    """模糊命中但无高置信匹配时返回 None（不把「桂林」当成某个景区）。"""
    from app.agent.tools import _pick_best_name_match

    class _P:
        def __init__(self, name):
            self.name_zh = name

    # 只有一个长名称的景区，用户说的是「桂林」→ 不应匹配
    cands = [_P("广西壮族自治区桂林市兴安县红军长征突破湘江烈士纪念碑园景区")]
    assert _pick_best_name_match(cands, "桂林") is None


def test_pick_best_name_match_exact_and_suffix() -> None:
    """精确相等与去后缀相等要命中。"""
    from app.agent.tools import _pick_best_name_match

    class _P:
        def __init__(self, name):
            self.name_zh = name

    cands = [_P("桂林市"), _P("桂林漓江景区")]
    hit = _pick_best_name_match(cands, "桂林")
    assert hit is not None and hit.name_zh == "桂林市"

    cands2 = [_P("桂林"), _P("桂林漓江景区")]
    hit2 = _pick_best_name_match(cands2, "桂林市")
    assert hit2 is not None and hit2.name_zh == "桂林"


def test_pick_best_name_match_station() -> None:
    """「桂林」→「桂林北站」这类站点后缀可以匹配。"""
    from app.agent.tools import _pick_best_name_match

    class _P:
        def __init__(self, name):
            self.name_zh = name

    cands = [_P("桂林北站"), _P("桂林漓江景区")]
    hit = _pick_best_name_match(cands, "桂林")
    assert hit is not None and hit.name_zh == "桂林北站"


# ---------------- 6. 裸数字回答当前追问项 ----------------
#
# 真 bug：追问「打算玩几天？」→ 用户回「3」→ 规则抽取只认「3 天」，
# 抽不到任何字段 → 判成「理解可能不准」→ 原样再问一遍，死循环（实测截图）。


@pytest.mark.parametrize("text,pending,check", [
    ("3", "days", lambda s: s.days == 3),
    ("1", "days", lambda s: s.days == 1),
    ("三天", "days", lambda s: s.days == 3),
    ("4", "party", lambda s: s.party.adults == 4),
    ("一个人", "party", lambda s: s.party.adults == 1),
    ("500", "budget_cny", lambda s: s.budget_cny == 500),
    ("9", "start_time", lambda s: s.start_time == "09:00"),
])
def test_apply_bare_answer(text, pending, check) -> None:
    from app.agent.fsm import apply_bare_answer

    slots = SlotsIn(locale="zh-CN")
    assert apply_bare_answer(slots, text, pending) is True
    assert check(slots)


@pytest.mark.parametrize("text,pending", [
    ("3", "origin"),      # 出发地不接受裸数字
    ("桂林", "days"),      # 不是数字，交给正式抽取
    ("3", None),          # 没有待答追问项，不猜
])
def test_apply_bare_answer_ignores_other_input(text, pending) -> None:
    from app.agent.fsm import apply_bare_answer

    assert apply_bare_answer(SlotsIn(locale="zh-CN"), text, pending) is False


@pytest.mark.asyncio
async def test_bare_number_answers_days_and_does_not_reask(monkeypatch) -> None:
    """端到端：答「3」后天数写 3、不再重复问天数、也不再报「理解不准」。"""
    async def _no_llm(text, base, locale):  # noqa: ANN001
        return None

    monkeypatch.setattr("app.agent.fsm._extract_with_llm", _no_llm)
    conv = _Conv({
        "locale": "zh-CN", "origin": ORIGIN, "days": 1,
        "party": {"adults": 1, "elders": 0, "children": 0},
        "start_date": "2026-12-11", "start_time": "09:00",
        "_confirmed": ["origin"], "_assumed": [], "_awaiting_ask": "days",
    })
    fsm = AgentFSM(None, conv, anon=False, user_id=None, guest_id="g")
    events = [ev async for ev in fsm.run({"text": "3"})]

    assert conv.slots["days"] == 3
    assert "days" in conv.slots["_confirmed"]
    warns = [e for e in events if e["event"] == "warning"
             and e["data"].get("code") == "UNDERSTANDING_UNCERTAIN"]
    assert not warns, "不应再报「理解可能不准」"
    asks = [e for e in events if e["event"] == "ask"]
    assert asks, "还缺同行人，应继续追问"
    assert asks[0]["data"]["slot"] != "days", "不能重复问天数"


@pytest.mark.asyncio
async def test_bare_number_answers_party(monkeypatch) -> None:
    """答「4」→ 同行人 4 人，追问前进到下一项。"""
    async def _no_llm(text, base, locale):  # noqa: ANN001
        return None

    monkeypatch.setattr("app.agent.fsm._extract_with_llm", _no_llm)
    conv = _Conv({
        "locale": "zh-CN", "origin": ORIGIN, "days": 2,
        "party": {"adults": 1, "elders": 0, "children": 0},
        "start_date": "2026-12-11", "start_time": "09:00",
        "_confirmed": ["origin", "days"], "_assumed": [], "_awaiting_ask": "party",
    })
    fsm = AgentFSM(None, conv, anon=False, user_id=None, guest_id="g")
    events = [ev async for ev in fsm.run({"text": "4"})]

    assert conv.slots["party"]["adults"] == 4
    asks = [e for e in events if e["event"] == "ask"]
    assert asks and asks[0]["data"]["slot"] != "party"
