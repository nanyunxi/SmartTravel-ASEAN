"""出发地改为「直接问 + 城市名解析」的回归（用户反馈"这么多景点让用户选择，直接去掉"）。

改动要点
--------
1. 出发地**不再弹候选卡**：原先 `OriginPicker` 会列出 `GET /pois` 返回的最多 200 条
   景区让用户点选，列表本身就是负担。现在改成普通问句，用户打字答城市名。
2. 城市名 → 城市中心坐标（`CITY_CENTERS`），名称明确标注「市中心」。
3. 用户明确说了具体站点（「桂林北站」「桂林两江机场」）时，不按城市中心处理，
   回退到 POI 精确匹配——否则会把用户说出的站点丢掉。
4. 缺 origin 时**不再发 slots 事件**（那是候选卡的数据源）。
"""
from __future__ import annotations

import os

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import pytest  # noqa: E402

from app.agent import slot_policy  # noqa: E402
from app.agent.fsm import AgentFSM, extract_slots_rules  # noqa: E402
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


def _base() -> SlotsIn:
    return SlotsIn(locale="zh-CN")


# ---------------- 1. 城市中心坐标表 ----------------


def test_city_centers_cover_all_14_cities() -> None:
    """14 城都要有中心坐标（否则用户说该城市时无法解析）。"""
    cities = {cn for _code, cn in slot_policy.CITY_CHOICES}
    assert set(slot_policy.CITY_CENTERS) == cities, (
        f"坐标表与 CITY_CHOICES 不一致：缺 {cities - set(slot_policy.CITY_CENTERS)}"
    )


def test_city_centers_coordinates_in_guangxi() -> None:
    """坐标必须落在广西范围内（防手抄错数字）。"""
    for cn, (lat, lng, label) in slot_policy.CITY_CENTERS.items():
        assert 20.5 <= lat <= 26.5, f"{cn} 纬度异常: {lat}"
        assert 104.0 <= lng <= 112.5, f"{cn} 经度异常: {lng}"
        assert "中心" in label, f"{cn} 的显示名应标明是市中心，实际 {label}"


# ---------------- 2. 城市名解析 ----------------


@pytest.mark.parametrize("text,expect_city", [
    ("桂林", "桂林市"),
    ("桂林市", "桂林市"),
    ("从桂林出发", "桂林市"),
    ("南宁", "南宁市"),
    ("北海市", "北海市"),
    ("柳州", "柳州市"),
])
def test_city_origin_parses_city_names(text, expect_city) -> None:
    hit = slot_policy.city_origin(text)
    assert hit is not None, f"{text} 应能解析出城市"
    assert hit[0] == expect_city
    assert "中心" in hit[3]


@pytest.mark.parametrize("text", [
    "桂林北站", "从桂林北站出发", "桂林两江机场", "南宁东站", "桂林漓江景区",
])
def test_city_origin_rejects_specific_places(text) -> None:
    """用户明确说了具体站点/景区时，不按城市中心处理。

    否则「从桂林北站出发」会被当成「桂林市中心」，把用户说出的站点丢掉。
    """
    assert slot_policy.city_origin(text) is None


def test_city_origin_returns_none_for_unknown() -> None:
    """识别不到城市返回 None（不猜）。"""
    assert slot_policy.city_origin("火星") is None
    assert slot_policy.city_origin("") is None
    assert slot_policy.city_origin("你好") is None


# ---------------- 3. 规则抽取写入 origin ----------------


def test_extract_origin_from_city_name() -> None:
    """「桂林」→ origin 用城市中心，poi_id 为空（不是具体点位）。"""
    slots, understood = extract_slots_rules("桂林", _base(), None)
    assert understood is True
    assert slots.origin is not None
    assert slots.origin.poi_id is None
    assert "桂林" in (slots.origin.name_zh or "")


def test_extract_origin_city_also_sets_destination() -> None:
    """说城市时同时作为目的地（用户说「去桂林」时二者一致）。"""
    slots, _u = extract_slots_rules("从桂林出发", _base(), None)
    assert slots.destination == ["桂林市"]
    assert slots.max_cities == 1


def test_extract_origin_prefers_poi_for_station(monkeypatch) -> None:
    """说了具体站点时走 POI 精确匹配（保留 poi_id）。

    2026-12-20 代码分类重构：`extract_slots_rules` 已从 `fsm.py` 搬到
    `slot_extraction.py`，因此 patch 目标改为该模块的 `get_poi`。
    """
    fake_poi = {"id": 11, "name_zh": "桂林北站", "lat": 25.286, "lng": 110.318}
    monkeypatch.setattr(
        "app.agent.slot_extraction.get_poi",
        lambda db, name=None, poi_id=None: fake_poi if name == "桂林北站" else None,
    )
    slots, _u = extract_slots_rules("从桂林北站出发", _base(), None)
    assert slots.origin is not None
    assert slots.origin.poi_id == 11


# ---------------- 4. 不再发候选卡 ----------------


@pytest.mark.asyncio
async def test_missing_origin_asks_instead_of_candidate_card(monkeypatch) -> None:
    """缺 origin → 发 ask 问句，不发 slots（候选卡数据源）。"""
    async def fake_llm(text, base, locale):
        return SlotsIn(days=2, origin=None,
                       party={"adults": 2, "elders": 0, "children": 0}, locale="zh-CN")

    monkeypatch.setattr("app.agent.fsm._extract_with_llm", fake_llm)
    fsm = AgentFSM(None, _Conv(), anon=False, user_id=1)
    events = [ev async for ev in fsm.run({"text": "玩两天，两个人"})]

    assert not [e for e in events if e["event"] == "slots"], "不应再发 slots"
    asks = [e for e in events if e["event"] == "ask"]
    assert asks, "应发 ask 追问"
    assert asks[0]["data"]["slot"] == "origin"
    assert asks[0]["data"]["options"] == [], "出发地不给选项"


@pytest.mark.asyncio
async def test_origin_answer_advances_flow(monkeypatch) -> None:
    """用户答「桂林」后，origin 写入且不再追问 origin。"""
    conv = _Conv()
    fsm = AgentFSM(None, conv, anon=False, user_id=1)
    # 先制造"缺 origin"状态
    conv.slots = {"locale": "zh-CN", "days": 2,
                  "party": {"adults": 2, "elders": 0, "children": 0},
                  "_confirmed": ["days", "party"]}
    events = [ev async for ev in fsm.run({"text": "桂林"})]
    asks = [e for e in events if e["event"] == "ask"]
    assert not any(a["data"].get("slot") == "origin" for a in asks), "答了城市后不该再问出发地"
    assert conv.slots.get("origin") is not None


# ---------------- 5. 前端不再需要 OriginPicker ----------------


def test_frontend_origin_picker_not_triggered_by_backend() -> None:
    """后端不再发 slots+missing=origin，前端就不会创建 OriginPicker 卡。

    前端 `stores/chat.ts` 建卡条件是 `ev.data.missing.includes('origin')`，
    后端既然不发 slots，这条路径自然不触发——无需改前端。
    """
    import inspect

    from app.agent import fsm as fsm_mod

    src = inspect.getsource(fsm_mod.AgentFSM._ask_or_wait)
    code = "\n".join(
        ln for ln in src.splitlines() if ln.strip() and not ln.strip().startswith("#")
    )
    assert 'self._ev("slots"' not in code, "追问流程不应再发 slots 事件"
