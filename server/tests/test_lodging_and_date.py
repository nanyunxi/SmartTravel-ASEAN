"""日期口语解析 + 住宿意图回归（真机实测的两处「听不懂」）。

场景：用户说「12月12号十点到」→ 时间对了、日期还是今天（默认）；
「定了象山酒店」→ 6 个封闭住宿区域都对不上，同一句「想住在哪个区域」
原样再问一遍，问到第 3 次静默跳过。这两个都是「它听不懂我说话」的直接来源。
"""
from __future__ import annotations

import os

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import pytest  # noqa: E402

from app.agent import lodging_resolve  # noqa: E402
from app.agent.fsm import _extract_start_date, extract_slots_rules  # noqa: E402
from app.schemas.slots import SlotsIn  # noqa: E402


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


# ---------------- 1. 日期口语 ----------------


@pytest.mark.parametrize("text,tail", [
    ("12月12号十点到", "12-12"),
    ("十二月十二日出发", "12-12"),
    ("1月5号", "01-05"),
    ("12月12", "12-12"),
])
def test_month_day_parsed(text, tail) -> None:
    d = _extract_start_date(text)
    assert d is not None, f"{text} 应解析出日期"
    assert d.endswith(tail), f"{text} → {d}"


def test_past_month_day_rolls_to_next_year() -> None:
    """1月5号在今天 12 月看来是明年（用户不会订昨天的行程）。"""
    d = _extract_start_date("1月5号")
    assert d is not None and d.startswith(str(int(d[:4]) )), d
    assert "-01-05" in d


def test_garbage_month_day_returns_none() -> None:
    assert _extract_start_date("13月40号") is None


def test_date_goes_into_slots() -> None:
    slots, _u = extract_slots_rules("12月12号十点到", SlotsIn(locale="zh-CN"), None)
    assert slots.start_date and slots.start_date.endswith("12-12")
    assert slots.start_time == "10:00"


# ---------------- 2. 住宿意图判定 ----------------


def test_named_hotel() -> None:
    i = lodging_resolve.classify("定了象山酒店", "lodging_area")
    assert i is not None and i.kind == "named" and i.name == "象山酒店"


def test_bare_district_name() -> None:
    """「象山」是区名（象山区）→ 桂林市区；这是接起封闭枚举与用户原话的桥。"""
    i = lodging_resolve.classify("象山", "lodging_area")
    assert i is not None and i.kind == "area" and i.area == "桂林市区"


def test_undecided() -> None:
    i = lodging_resolve.classify("还没定，你推荐", "lodging_area")
    assert i is not None and i.kind == "undecided"


def test_no_pref() -> None:
    i = lodging_resolve.classify("住宿不限", "lodging_area")
    assert i is not None and i.kind == "any"


def test_origin_sentence_is_not_lodging() -> None:
    """「从桂林出发去阳朔」不是在答住宿——防误判。"""
    assert lodging_resolve.classify("从桂林出发去阳朔", "lodging_area") is None


def test_unknown_lodging() -> None:
    i = lodging_resolve.classify("火星营地", "lodging_area")
    assert i is not None and i.kind == "unknown"


def test_area_of_place_walks_prefixes() -> None:
    assert lodging_resolve.area_of_place("象山酒店") == "桂林市区"
    assert lodging_resolve.area_of_place("阳朔悦榕庄酒店") == "阳朔县"


# ---------------- 3. 端到端 ----------------


@pytest.mark.asyncio
async def test_named_hotel_becomes_origin(monkeypatch) -> None:
    """用户定了酒店 → 以用户为准：该店坐标成为行程起点，区域随之落定。"""
    monkeypatch.setattr("app.agent.fsm._extract_with_llm", _no_llm)
    monkeypatch.setattr("app.services.lodging.locate",
                        lambda name, city: {"name": name, "lat": 25.24, "lng": 110.28,
                                            "district": "象山区", "city": "桂林市", "address": ""})
    conv = _Conv({"locale": "zh-CN", "destination": ["桂林市"],
                  "_confirmed": ["destination"], "origin": {"name": "桂林市中心", "name_zh": "桂林市中心", "lat": 25.27, "lng": 110.29, "poi_id": None}})
    from app.agent.fsm import AgentFSM

    fsm = AgentFSM(None, conv, anon=False, user_id=None, guest_id="g")
    events = [ev async for ev in fsm.run({"text": "定了象山酒店"})]

    asks = [e["data"].get("slot") for e in events if e["event"] == "ask"]
    assert "lodging_area" not in asks, "定了酒店还问区域，就是没听懂"
    origin = conv.slots.get("origin") or {}
    assert origin.get("name") == "象山酒店", "起点应改为用户指定的酒店（不含「定了」）"
    assert abs((origin.get("lat") or 0) - 25.24) < 1e-6
    assert conv.slots.get("lodging_area") == "桂林市区"
    assert {"lodging_area", "origin"} <= set(conv.slots.get("_confirmed") or [])


@pytest.mark.asyncio
async def test_undecided_uses_recommendation(monkeypatch) -> None:
    """「还没定，你推荐」→ 按目的地给一个区域（桂林市 → 桂林市区）。"""
    monkeypatch.setattr("app.agent.fsm._extract_with_llm", _no_llm)
    conv = _Conv({"locale": "zh-CN", "destination": ["桂林市"],
                  "_confirmed": ["destination"], "_awaiting_ask": "lodging_area"})
    from app.agent.fsm import AgentFSM

    fsm = AgentFSM(None, conv, anon=False, user_id=None, guest_id="g")
    events = [ev async for ev in fsm.run({"text": "还没定，你推荐"})]

    asks = [e["data"].get("slot") for e in events if e["event"] == "ask"]
    assert "lodging_area" not in asks
    assert conv.slots.get("lodging_area") == "桂林市区"
    assert conv.slots.get("origin"), "推荐区域时应给出片区中心作为起点"


@pytest.mark.asyncio
async def test_unknown_lodging_warns_instead_of_repeating(monkeypatch) -> None:
    """认不出时：发 LODGING_NOT_RECOGNISED 警告 + 问句摊开可选项，而不是原样复读。"""
    monkeypatch.setattr("app.agent.fsm._extract_with_llm", _no_llm)
    monkeypatch.setattr("app.services.lodging.locate", lambda name, city: None)
    conv = _Conv({"locale": "zh-CN", "destination": ["桂林市"],
                  "start_time": "10:00",
                  "_confirmed": ["destination", "origin", "days", "party", "start_time"],
                  "_awaiting_ask": "lodging_area"})
    from app.agent.fsm import AgentFSM

    fsm = AgentFSM(None, conv, anon=False, user_id=None, guest_id="g")
    events = [ev async for ev in fsm.run({"text": "定了无字碑大酒店"})]

    warns = [e["data"].get("code") for e in events if e["event"] == "warning"]
    assert "LODGING_NOT_RECOGNISED" in warns
    asks = [e for e in events if e["event"] == "ask" and e["data"].get("slot") == "lodging_area"]
    assert asks, "认不出时仍应追问（但带纠错提示）"


@pytest.mark.asyncio
async def test_date_no_longer_silently_defaulted(monkeypatch) -> None:
    """「12月12号十点到」→ start_date 落地，不再显示「今天（默认）」。"""
    monkeypatch.setattr("app.agent.fsm._extract_with_llm", _no_llm)
    conv = _Conv({"locale": "zh-CN", "destination": ["桂林市"],
                  "_confirmed": ["destination", "origin", "days", "party"]})
    from app.agent.fsm import AgentFSM

    fsm = AgentFSM(None, conv, anon=False, user_id=None, guest_id="g")
    events = [ev async for ev in fsm.run({"text": "12月12号十点到"})]

    start_date = conv.slots.get("start_date")
    assert start_date and start_date.endswith("12-12"), f"日期没落地：{start_date}"
    asked = [e["data"].get("slot") for e in events if e["event"] == "ask"]
    assert "start_date" not in asked


# ---------------- 4. C1：空天降级 ----------------


def _day(i: int, stops: list[dict]) -> dict:
    return {"day_index": i, "stops": stops}


def test_trailing_empty_days_dropped() -> None:
    """用户要 3 天、池子只够 2 天 → 输出 2 天 + 请求/实排标记，不再 EMPTY_DAY。"""
    from app.services.itinerary import drop_unfilled_days

    plan = {"days": [_day(1, [{"poi_id": 1}]), _day(2, [{"poi_id": 2}]), _day(3, [])]}
    assert drop_unfilled_days(plan, 3) is True
    assert plan["days_filled"] == 2 and plan["days_requested"] == 3
    assert len(plan["days"]) == 2


def test_full_plan_untouched() -> None:
    from app.services.itinerary import drop_unfilled_days

    plan = {"days": [_day(1, [{"poi_id": 1}]), _day(2, [{"poi_id": 2}]), _day(3, [{"poi_id": 3}])]}
    assert drop_unfilled_days(plan, 3) is False
    assert len(plan["days"]) == 3 and "days_filled" not in plan


def test_all_empty_not_degraded() -> None:
    """一个站点都没有 → 不降级，如实交给校验器报 EMPTY_PLAN。"""
    from app.services.itinerary import drop_unfilled_days

    plan = {"days": [_day(1, []), _day(2, [])]}
    assert drop_unfilled_days(plan, 2) is False
    assert len(plan["days"]) == 2


def test_middle_empty_kept_and_reported() -> None:
    """中段空天说明是排程问题而非池子耗尽，如实交给校验器。"""
    from app.services.itinerary import drop_unfilled_days

    plan = {"days": [_day(1, [{"poi_id": 1}]), _day(2, []), _day(3, [{"poi_id": 3}])]}
    assert drop_unfilled_days(plan, 3) is False
    assert len(plan["days"]) == 3
