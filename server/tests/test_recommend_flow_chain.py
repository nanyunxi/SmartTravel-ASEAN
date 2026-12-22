"""首页推荐入口 → 选城市 → 排程 完整链路回归。

用户报告：「点击首页景点之后选择了一个城市，显示已确认之后就没反应了」。

根因（两个）：
1. `recommend_city` 只写 destination、不写 origin → 下一轮追问 origin；
   用户答「两天」填的是 days 不是 origin → 一直问 origin → **死循环**。
2. 城市追问给 14 个选项按钮（用户明确要求"不要选项，直接问"）。

修复：
1. 选城市时用该城市中心坐标**同时写 origin**（用户没明确说过出发地时）
2. 城市追问 options 改为空数组
"""
from __future__ import annotations

import os

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import pytest  # noqa: E402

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


@pytest.mark.asyncio
async def test_recommend_city_ask_has_no_options(monkeypatch) -> None:
    """首页景点入口后的城市追问**不给任何选项**（任务 2.5）。

    14 城按钮 = 暗示「必须按我们的格式说话」，用户实测抱怨的正是这一点。

    **2026-12-22 补充**：追问只在「有推荐结果且未知城市」时发生；
    原用例传 db=None（推荐为空）在新逻辑下不追问，故桩一个非空推荐。
    """
    from app.services import recommend as rec_svc

    monkeypatch.setattr(rec_svc, "recommend", lambda *a, **k: {
        "scope": "sights", "city": None,
        "items": [{"poi_id": 1, "name": "西街", "open_hours": None,
                   "ticket": None, "citations": []}],
    })

    fsm = AgentFSM(None, _Conv(), anon=False, user_id=1)
    events = [ev async for ev in fsm._run_recommend(
        {"scope": "sights", "intent": "recommend"}, None, ""
    )]
    city_asks = [e for e in events
                 if e["event"] == "ask" and e["data"].get("slot") == "recommend_city"]
    assert len(city_asks) == 1
    assert city_asks[0]["data"]["options"] == [], "城市追问不应再给按钮"


@pytest.mark.asyncio
async def test_route_entry_city_ask_has_no_buttons() -> None:
    """线路入口的城市追问同样不给按钮。"""
    fsm = AgentFSM(None, _Conv(), anon=False, user_id=1)
    events = [ev async for ev in fsm._ask_city_then_plan()]
    asks = [e for e in events if e["event"] == "ask"]
    assert len(asks) == 1
    assert asks[0]["data"]["options"] == []


@pytest.mark.asyncio
async def test_select_city_sets_origin_too() -> None:
    """选城市时同时写 destination 与 origin，避免随后追问 origin 死循环。"""
    conv = _Conv()
    fsm = AgentFSM(None, conv, anon=False, user_id=1)
    events = [ev async for ev in fsm.run(
        {"choice": {"slot": "recommend_city", "value": ["桂林市"]}}
    )]
    # 不应追问 origin（这正是用户报告的卡死点）
    asks = [e for e in events if e["event"] == "ask"]
    assert not any(e["data"].get("slot") == "origin" for e in asks), (
        f"选城市后不该再问 origin，实际追问: {[e['data'].get('slot') for e in asks]}"
    )
    # destination 与 origin 都要写入
    assert conv.slots.get("destination") == ["桂林市"]
    assert conv.slots.get("origin") is not None
    assert "桂林" in (conv.slots["origin"].get("name_zh") or "")


@pytest.mark.asyncio
async def test_select_city_preserves_explicit_origin() -> None:
    """用户已明确说过出发地时，选城市不覆盖 origin。"""
    conv = _Conv({
        "locale": "zh-CN",
        "origin": {"name": "南宁东站", "name_zh": "南宁东站",
                   "lat": 22.8, "lng": 108.4, "poi_id": 12},
    })
    fsm = AgentFSM(None, conv, anon=False, user_id=1)
    [ev async for ev in fsm.run(
        {"choice": {"slot": "recommend_city", "value": ["桂林市"]}}
    )]
    assert conv.slots["origin"]["name_zh"] == "南宁东站", "不应覆盖用户已说的出发地"


@pytest.mark.asyncio
async def test_recommend_flow_text_city_advances_to_days() -> None:
    """直接问模式下，用户用文本答城市 → 接着问 days（不是卡在 origin）。"""
    conv = _Conv()
    # 模拟已处于"问城市"状态
    fsm = AgentFSM(None, conv, anon=False, user_id=1)
    events = [ev async for ev in fsm.run({"text": "桂林", "locale": "zh-CN"})]
    asks = [e["data"].get("slot") for e in events if e["event"] == "ask"]
    assert "origin" not in asks, f"答城市后不该问 origin，实际 {asks}"
    assert conv.slots.get("destination") == ["桂林市"]
    assert conv.slots.get("origin") is not None


def test_city_centers_used_by_recommend_city() -> None:
    """所有可选城市都有中心坐标（否则选了城市也无法写 origin）。"""
    from app.agent import slot_policy

    cities = {cn for _code, cn in slot_policy.CITY_CHOICES}
    assert cities <= set(slot_policy.CITY_CENTERS)
