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


def test_named_hotel_without_suffix() -> None:
    """连锁品牌口语常不带「酒店」二字（实测：定了象鼻山附近的城市便捷）。

    语义归一层 §②：修饰词剥离——锚点（象鼻山）与名称（城市便捷）分开捕获。
    """
    i = lodging_resolve.classify("定了象鼻山附近的城市便捷", "lodging_area")
    assert i is not None and i.kind == "named"
    assert i.name == "城市便捷" and i.anchor == "象鼻山"


def test_named_hotel_anchor_from_suffixed_name() -> None:
    """带后缀名 + 地名前缀：「住在象鼻山旁边的悦榕庄」→ name=悦榕庄, anchor=象鼻山。"""
    i = lodging_resolve.classify("住在象鼻山旁边的悦榕庄", "lodging_area")
    assert i is not None and i.kind == "named"
    assert i.name == "悦榕庄" and i.anchor == "象鼻山"


def test_area_nearby_sentence() -> None:
    """「七星区象山景区附近」：行政区/地标 + 方位词 → 区域归一（桂林市区）。"""
    i = lodging_resolve.classify("七星区象山景区附近", "lodging_area")
    assert i is not None and i.kind == "area" and i.area == "桂林市区"


def test_anchor_map() -> None:
    """地名锚点映射（§④）：象鼻山/西街/北海银滩 → 对应住宿区域。"""
    assert lodging_resolve.anchor_area("象鼻山") == "桂林市区"
    assert lodging_resolve.anchor_area("象山景区") == "桂林市区"
    assert lodging_resolve.anchor_area("西街") == "阳朔县"
    assert lodging_resolve.anchor_area("北海银滩") == "北海市区"
    assert lodging_resolve.anchor_area("不存在的地方") is None


def test_named_hotel_bare_brand() -> None:
    i = lodging_resolve.classify("订了亚朵", "lodging_area")
    assert i is not None and i.kind == "named" and i.name == "亚朵"


def test_bare_name_rejects_dates_and_durations() -> None:
    """动词后面跟的不是店名（天数/日期）不能被当成酒店。"""
    i = lodging_resolve.classify("定了3天2晚", "lodging_area")
    assert i is None or i.kind != "named"
    i2 = lodging_resolve.classify("定了2026-12-11", "lodging_area")
    assert i2 is None or i2.kind != "named"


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
async def test_named_hotel_without_suffix_becomes_origin(monkeypatch) -> None:
    """「定了象鼻山附近的城市便捷」：定位成功 → 规范店名做起点，区域随之落定。"""
    monkeypatch.setattr("app.agent.fsm._extract_with_llm", _no_llm)
    monkeypatch.setattr("app.services.lodging.locate",
                        lambda name, city: {"name": "城市便捷酒店(桂林象山店)", "lat": 25.2427, "lng": 110.2935,
                                            "district": "秀峰区", "city": "桂林市", "address": ""})
    conv = _Conv({"locale": "zh-CN", "destination": ["桂林市"],
                  "_confirmed": ["destination"], "origin": {"name": "桂林市中心", "name_zh": "桂林市中心", "lat": 25.27, "lng": 110.29, "poi_id": None}})
    from app.agent.fsm import AgentFSM

    fsm = AgentFSM(None, conv, anon=False, user_id=None, guest_id="g")
    events = [ev async for ev in fsm.run({"text": "定了象鼻山附近的城市便捷"})]

    asks = [e["data"].get("slot") for e in events if e["event"] == "ask"]
    assert "lodging_area" not in asks, "听懂了就不该再问区域"
    origin = conv.slots.get("origin") or {}
    assert origin.get("name") == "城市便捷酒店(桂林象山店)", "起点标签应为高德规范店名"
    assert abs((origin.get("lat") or 0) - 25.2427) < 1e-6
    assert conv.slots.get("lodging_area") == "桂林市区"


@pytest.mark.asyncio
async def test_undecided_gives_real_recommendation_then_adopts(monkeypatch) -> None:
    """规范 A：「还没定，你推荐」→ 真推荐（候选列表，不写槽位）；
    「按你推荐的来」→ 第一个被采用且回显。全程无「理解可能不准」。"""
    monkeypatch.setattr("app.agent.fsm._extract_with_llm", _no_llm)
    # 固定候选（不依赖真实高德网络）：两查一区域
    from app.services import lodging as lodging_svc

    monkeypatch.setattr(lodging_svc, "recommend", lambda city, area=None, limit=5: [
        lodging_svc.Lodging(name="阳朔金豪酒店", area="阳朔县", rating=4.8, address="响水路"),
        lodging_svc.Lodging(name="桂林沐兰小院民宿", area="秀峰区", rating=4.7, address="安新北路"),
    ])
    conv = _Conv({"locale": "zh-CN", "destination": ["桂林市"],
                  "_confirmed": ["destination"], "_awaiting_ask": "lodging_area"})
    from app.agent.fsm import AgentFSM

    fsm = AgentFSM(None, conv, anon=False, user_id=None, guest_id="g")
    events = [ev async for ev in fsm.run({"text": "还没定，你推荐"})]

    # 第 1 轮：给候选列表（explain 事件），不写槽位、不再追问住宿
    asks = [e["data"].get("slot") for e in events if e["event"] == "ask"]
    assert "lodging_area" not in asks, "推荐轮不该再追问住宿"
    explains = "".join(e["data"].get("text") or "" for e in events if e["event"] == "explain_delta")
    assert "阳朔金豪酒店" in explains and "按你推荐的来" in explains, f"候选列表缺失：{explains!r}"
    assert not conv.slots.get("lodging_area"), "规范 A 第 5 点：推荐轮不写槽位"
    assert conv.slots.get("_lodging_reco"), "候选应持久化，供下一轮表态采纳"

    # 第 2 轮：表态 → 第一个候选被采用并写槽位（酒店候选：定位写起点 + 区域归一）
    def fake_locate(name: str, city: str | None) -> dict | None:
        if "阳朔金豪" in name:
            return {"name": name, "lat": 24.776, "lng": 110.494,
                    "district": "阳朔县", "city": "桂林市", "address": "响水路"}
        return None

    monkeypatch.setattr(lodging_svc, "locate", fake_locate)
    events2 = [ev async for ev in fsm.run({"text": "按你推荐的来"})]
    asks2 = [e["data"].get("slot") for e in events2 if e["event"] == "ask"]
    assert "lodging_area" not in asks2, "表态后不该再问住宿"
    assert conv.slots.get("lodging_area") == "阳朔县", "应采纳第一个候选并归一区域"
    assert (conv.slots.get("origin") or {}).get("name") == "阳朔金豪酒店", "酒店候选：坐标作起点"
    assert {"lodging_area", "origin"} <= set(conv.slots.get("_confirmed") or [])
    assert not (conv.slots.get("_lodging_reco")), "采纳后清空候选"


@pytest.mark.asyncio
async def test_unknown_lodging_accepts_free_text(monkeypatch) -> None:
    """语义归一层 §③：unmappable → 带保留的接受。说了具体住处但映射不出 →
    原文写入槽位继续推进，绝不报错重问、不警告连发。"""
    monkeypatch.setattr("app.agent.fsm._extract_with_llm", _no_llm)
    monkeypatch.setattr("app.services.lodging.locate", lambda name, city: None)
    conv = _Conv({"locale": "zh-CN", "destination": ["桂林市"],
                  "start_time": "10:00",
                  "_confirmed": ["destination", "origin", "days", "party", "start_time"],
                  "_awaiting_ask": "lodging_area"})
    from app.agent.fsm import AgentFSM

    fsm = AgentFSM(None, conv, anon=False, user_id=None, guest_id="g")
    events = [ev async for ev in fsm.run({"text": "定了漓江边的小院子"})]

    warns = [e["data"].get("code") for e in events if e["event"] == "warning"]
    assert "LODGING_NOT_RECOGNISED" not in warns, "保留原文接受，不再发「没认出」警告"
    asks = [e["data"].get("slot") for e in events if e["event"] == "ask"]
    assert "lodging_area" not in asks, "unmappable 不重问"
    assert conv.slots.get("lodging_area") == "漓江边的小院子", "原文应保留进槽位（摘要可见）"


@pytest.mark.asyncio
async def test_anchor_located_when_hotel_not_found(monkeypatch) -> None:
    """规范 #3：酒店搜不到 → 按锚点搜（象鼻山高德可查）→ 锚点坐标作起点 + 区域归一。"""
    monkeypatch.setattr("app.agent.fsm._extract_with_llm", _no_llm)

    def fake_locate(name: str, city: str | None) -> dict | None:
        if "城市便捷" in name:
            return None  # 酒店搜不到
        if "象鼻山" in name:
            return {"name": "象鼻山景区", "lat": 25.2427, "lng": 110.2935,
                    "district": "象山区", "city": "桂林市", "address": ""}
        return None

    monkeypatch.setattr("app.services.lodging.locate", fake_locate)
    conv = _Conv({"locale": "zh-CN", "destination": ["桂林市"],
                  "_confirmed": ["destination"], "origin": {"name": "桂林市中心", "name_zh": "桂林市中心", "lat": 25.27, "lng": 110.29, "poi_id": None}})
    from app.agent.fsm import AgentFSM

    fsm = AgentFSM(None, conv, anon=False, user_id=None, guest_id="g")
    events = [ev async for ev in fsm.run({"text": "定了象鼻山附近的城市便捷"})]

    asks = [e["data"].get("slot") for e in events if e["event"] == "ask"]
    assert "lodging_area" not in asks
    origin = conv.slots.get("origin") or {}
    assert origin.get("name") == "象鼻山景区", "锚点兜底：以象鼻山坐标为起点"
    assert abs((origin.get("lat") or 0) - 25.2427) < 1e-6
    assert conv.slots.get("lodging_area") == "桂林市区", "象鼻山锚定桂林市区"


@pytest.mark.asyncio
async def test_second_ask_uses_retry_copy(monkeypatch) -> None:
    """规范 #4：同一槽位第 2 问换文案（question_key 变为 ask.retry.<slot>），
    且不再逐字复读、不再发警告条。"""
    monkeypatch.setattr("app.agent.fsm._extract_with_llm", _no_llm)
    monkeypatch.setattr("app.services.lodging.locate", lambda name, city: None)
    conv = _Conv({"locale": "zh-CN", "destination": ["桂林市"],
                  "start_time": "10:00",
                  "_confirmed": ["destination", "origin", "days", "party", "start_time"],
                  "_awaiting_ask": "lodging_area"})
    from app.agent.fsm import AgentFSM

    fsm = AgentFSM(None, conv, anon=False, user_id=None, guest_id="g")
    # 第 1 轮：答一句和住宿无关的（不算 unmappable 住处，classify 返回 None → 走抽取 → 重问）
    events = [ev async for ev in fsm.run({"text": "帮我排得紧凑一点"})]
    asks = [e for e in events if e["event"] == "ask" and e["data"].get("slot") == "lodging_area"]
    assert asks, "第 1 问照常"
    assert asks[0]["data"]["question_key"] == "ask.lodging_area"

    # 第 2 轮：还是答不上 → 第 2 问必须换文案
    events2 = [ev async for ev in fsm.run({"text": "再想想"})]
    asks2 = [e for e in events2 if e["event"] == "ask" and e["data"].get("slot") == "lodging_area"]
    assert asks2, "第 2 问仍要问（但换策略）"
    assert asks2[0]["data"]["question_key"] == "ask.retry.lodging_area", "第 2 问换 retry 文案"
    warns2 = [e["data"].get("code") for e in events2 if e["event"] == "warning"]
    assert "LODGING_NOT_RECOGNISED" not in warns2, "第 2 问不再发警告条"


def test_meal_pref_spicy_pair_mapping() -> None:
    """规范 #1：正反口味词成对登记。喜欢吃辣→spicy；不吃辣仍→light。"""
    s, understood = extract_slots_rules("喜欢吃辣", SlotsIn(locale="zh-CN"), None)
    assert understood and "spicy" in (s.meal_pref or []), "「喜欢吃辣」应归一到 spicy"
    s2, _ = extract_slots_rules("无辣不欢", SlotsIn(locale="zh-CN"), None)
    assert "spicy" in (s2.meal_pref or [])
    s3, _ = extract_slots_rules("不吃辣", SlotsIn(locale="zh-CN"), None)
    assert "spicy" not in (s3.meal_pref or []) and "light" in (s3.meal_pref or []), "回归：不吃辣仍 light"


@pytest.mark.asyncio
async def test_meal_pref_no_answer_adopts_default(monkeypatch) -> None:
    """实测回归：问用餐偏好答「没有」→ 采用默认（空偏好）继续推进。
    不再重问、不弹「理解可能不准」——「没有」是附加追问的正当否定回答。"""
    monkeypatch.setattr("app.agent.fsm._extract_with_llm", _no_llm)
    conv = _Conv({"locale": "zh-CN", "destination": ["南宁市"],
                  "start_time": "10:00",
                  "_confirmed": ["destination", "origin", "days", "party", "start_time"],
                  "_awaiting_ask": "meal_pref"})
    from app.agent.fsm import AgentFSM

    fsm = AgentFSM(None, conv, anon=False, user_id=None, guest_id="g")
    events = [ev async for ev in fsm.run({"text": "没有"})]

    asks = [e["data"].get("slot") for e in events if e["event"] == "ask" and e["data"].get("slot") == "meal_pref"]
    assert not asks, "「没有」不该再问用餐偏好"
    warns = [e["data"].get("code") for e in events if e["event"] == "warning"]
    assert "UNDERSTANDING_UNCERTAIN" not in warns, "不该弹「理解可能不准」"
    # 与「是的/先用默认」同一条纪律：附加项的同意记 assumed（标注"按默认假设"），不记 confirmed
    assert "meal_pref" in (conv.slots.get("_assumed") or []), "空偏好应按默认采用并标注 assumed"


def test_identity_question_short_circuits() -> None:
    """规范 B：「你是什么模型」→ identity 分类，不进任何槽位抽取。"""
    from app.agent.intent_router import IntentRouter

    r = IntentRouter().resolve("你是什么模型")
    assert r.intent == "general_chat" and r.payload.get("kind") == "identity"
    r2 = IntentRouter().resolve("帮我写代码")
    assert r2.intent == "general_chat" and r2.payload.get("kind") == "off_topic"
    r3 = IntentRouter().resolve("阳朔适合带老人吗")
    assert r3.intent == "general_chat" and r3.payload.get("kind") == "plan_chitchat"


@pytest.mark.asyncio
async def test_identity_does_not_consume_ask_round(monkeypatch) -> None:
    """规范 B 验收：规划中途问「你是什么模型」→ 统一口径 + 拉回，
    摘要无变化、住宿追问的轮次计数没涨。"""
    monkeypatch.setattr("app.agent.fsm._extract_with_llm", _no_llm)
    conv = _Conv({"locale": "zh-CN", "destination": ["桂林市"],
                  "start_time": "10:00",
                  "_confirmed": ["destination", "origin", "days", "party", "start_time"],
                  "_awaiting_ask": "lodging_area"})
    from app.agent.fsm import AgentFSM

    fsm = AgentFSM(None, conv, anon=False, user_id=None, guest_id="g")
    events = [ev async for ev in fsm.run({"text": "你是什么模型"})]

    done = next(e for e in events if e["event"] == "done")
    assert done["data"].get("clarification") is True
    assert done["data"].get("clarification_key") == "clarify.chat.identity"
    assert not conv.slots.get("lodging_area"), "不写任何槽位"
    assert not (conv.slots.get("_ask_counts") or {}), "不消耗追问轮次"
    warns = [e["data"].get("code") for e in events if e["event"] == "warning"]
    assert "UNDERSTANDING_UNCERTAIN" not in warns, "不触发「理解可能不准」"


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
