"""任务 5：住宿区域 → 行程起点（决策 D3-A）。

用户选「住在西街附近」时，期望是「从住的地方出发」而不是「从某个景区出发」。
区域级建议没有具体酒店，所以取片区**中心点**作 origin，并在名称里写清是区域中心，
不让用户误以为是精确酒店位置（验收 #5：选区域后 slots.origin 有值且坐标合理）。
"""
from __future__ import annotations

import os

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import pytest  # noqa: E402

from app.agent import slot_policy  # noqa: E402
from app.agent.fsm import AgentFSM  # noqa: E402


class _FakeConv:
    def __init__(self, slots=None):
        self.id = 7
        self.user_id = 1
        self.guest_id = None
        self.title = "新对话"
        self.ask_round = 0
        self.slots = slots or {"locale": "zh-CN"}
        self.session_generation = 1
        self.session_state_version = 1
        self.active_state = "EXTRACT"
        self.last_active_at = None


def _sane(lat: float, lng: float) -> bool:
    """广西范围粗校验：坐标必须落在这个区间，否则说明写错了（比如把 lng/lat 颠倒）。"""
    return 20.0 <= lat <= 27.0 and 104.0 <= lng <= 113.0


def test_all_lodging_areas_have_centers() -> None:
    """每个可选住宿区域都必须有中心坐标，否则用户选了区域却没法当起点。"""
    for area in slot_policy.LODGING_AREAS:
        center = slot_policy.lodging_area_origin(area)
        assert center is not None, f"{area} 缺中心坐标"
        label, lat, lng = center
        assert _sane(lat, lng), f"{area} 坐标越界: {lat},{lng}"
        assert "住宿区域中心" in label, f"{area} 的名称必须写清是区域中心，避免冒充具体酒店"


def test_unknown_area_returns_none() -> None:
    assert slot_policy.lodging_area_origin("不存在的地方") is None
    assert slot_policy.lodging_area_origin("") is None


@pytest.mark.asyncio
async def test_lodging_choice_sets_origin() -> None:
    """验收 #5：选住宿区域后 slots.origin 有值且坐标合理。"""
    fsm = AgentFSM(None, _FakeConv(), anon=False, user_id=1)
    [ev async for ev in fsm._apply_choice_and_continue({"slot": "lodging_area", "value": "阳朔县"})]

    slots = fsm.conv.slots
    assert slots["lodging_area"] == "阳朔县"
    origin = slots.get("origin")
    assert origin is not None, "选住宿区域后必须写入 origin（否则『按酒店规划起点』没落地）"
    assert _sane(origin["lat"], origin["lng"]), f"起点坐标不合理: {origin}"
    assert origin["poi_id"] is None, "住宿区域不是 POI，poi_id 必须为空"
    assert "住宿区域中心" in origin["name"]
    # 已经用住宿区域表达了位置，不该再问一遍「从哪出发」
    assert "origin" in slots.get("_confirmed", [])


@pytest.mark.asyncio
async def test_lodging_choice_rejects_unknown_area() -> None:
    fsm = AgentFSM(None, _FakeConv(), anon=False, user_id=1)
    events = [ev async for ev in fsm._apply_choice_and_continue(
        {"slot": "lodging_area", "value": "火星基地"}
    )]
    assert events[0]["event"] == "error"
    assert events[0]["data"]["code"] == "VALIDATION_ERROR"
    # 不能因为收到非法值就把 origin 改坏
    assert fsm.conv.slots.get("origin") is None


@pytest.mark.asyncio
async def test_lodging_origin_is_usable_for_solving() -> None:
    """起点必须是 SlotsIn.origin 的合法形状（lat/lng 必填、poi_id 可空）。"""
    fsm = AgentFSM(None, _FakeConv(), anon=False, user_id=1)
    [ev async for ev in fsm._apply_choice_and_continue({"slot": "lodging_area", "value": "桂林市区"})]
    from app.schemas.slots import SlotsIn

    parsed = SlotsIn(**fsm.conv.slots)
    assert parsed.origin is not None
    assert parsed.origin.poi_id is None
    assert parsed.origin.lat == 25.274
