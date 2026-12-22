"""推荐卡瘦身 + 无选项追问的回归（用户反馈"不要超级长的景点词条"）。

用户原话：「我需要的是多轮对话确认需求而不是给一个超级长的景点词条让用户选择。」

改动：
1. `recommend.DEFAULT_LIMIT` 6 → 3（6 条 × 4 行事实 = 一屏长文，淹没真正要问的问题）
2. `recommend_city` 追问 `options` 恒为空（不再给 14 个城市按钮）
3. 前端 `RecommendCard` 把营业时间/门票/出处折叠进 `<details>`

为什么这些必须有测试：它们都是"体验回归"——一旦有人把 6 条或 14 按钮加回来，
功能不会报错，但用户会重新看到一屏长清单。这类退化只能靠断言守住。
"""
from __future__ import annotations

import os

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import pytest  # noqa: E402

from app.agent.fsm import AgentFSM  # noqa: E402
from app.services import recommend as rec  # noqa: E402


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


# ---------------- 推荐条数 ----------------


def test_default_limit_is_three() -> None:
    """默认只推 3 条（不是 6 条长清单）。"""
    assert rec.DEFAULT_LIMIT == 3


def test_default_limit_bounded() -> None:
    """上限不能再涨回去：超过 3 条在手机上就是一屏长文。"""
    assert rec.DEFAULT_LIMIT <= 3


# ---------------- 城市追问无选项 ----------------


@pytest.mark.asyncio
async def test_recommend_city_ask_no_options(monkeypatch) -> None:
    """首页景点入口后的城市追问**不给**任何按钮（任务 2.5）。

    曾经的 14 城按钮把「自由说话」引导成「必须点一个」——用户实测反馈
    就是「必须固定选项才懂」。现在只问不摆选项，城市名从自由文本识别。

    **2026-12-22 补充**：追问只在「有推荐结果且未知城市」时发生。
    原用例传 db=None（推荐为空），新逻辑下空结果不追问
    （换城市只会再得一个空列表），所以这里桩一个非空推荐。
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
    assert len(city_asks) == 1, "有结果且未知城市时应追问一次"
    assert city_asks[0]["data"]["options"] == [], "城市追问不应再给按钮"


@pytest.mark.asyncio
async def test_city_scope_does_not_ask_city(monkeypatch) -> None:
    """问的就是城市时，**不再反问城市**（2026-12-22 修）。

    实测问题：用户问「你推荐去什么城市」→ 系统推荐完又反问「你想去哪个城市」，
    用户觉得「我不是刚问了你吗」。
    """
    from app.services import recommend as rec_svc

    monkeypatch.setattr(rec_svc, "recommend", lambda *a, **k: {
        "scope": "city", "city": None,
        "items": [{"poi_id": None, "city": "桂林市", "name": "桂林市",
                   "reason": "桂林市：2 个 5A", "citations": []}],
    })

    fsm = AgentFSM(None, _Conv(), anon=False, user_id=1)
    events = [ev async for ev in fsm._run_recommend(
        {"scope": "city", "intent": "recommend"}, None, ""
    )]
    slots = [e["data"].get("slot") for e in events if e["event"] == "ask"]
    assert "recommend" in slots, "应出城市推荐卡"
    assert "recommend_city" not in slots, "问城市时不该再反问城市"


@pytest.mark.asyncio
async def test_route_city_ask_has_no_buttons() -> None:
    """线路入口的城市追问同样不给按钮。"""
    fsm = AgentFSM(None, _Conv(), anon=False, user_id=1)
    events = [ev async for ev in fsm._ask_city_then_plan()]
    asks = [e for e in events if e["event"] == "ask"]
    assert asks
    assert asks[0]["data"]["options"] == []


@pytest.mark.asyncio
async def test_recommend_card_still_emitted_once() -> None:
    """推荐卡仍是一次成型（不为每条内容发多个事件）。"""
    fsm = AgentFSM(None, _Conv(), anon=False, user_id=1)
    events = [ev async for ev in fsm._run_recommend(
        {"scope": "sights", "intent": "recommend"}, None, ""
    )]
    rec_cards = [e for e in events
                 if e["event"] == "ask" and e["data"].get("slot") == "recommend"]
    assert len(rec_cards) == 1, "推荐卡应只发一次"


@pytest.mark.asyncio
async def test_recommend_flow_has_no_solve_or_plan() -> None:
    """推荐分支不进求解器（无 SOLVE / plan 事件）。"""
    fsm = AgentFSM(None, _Conv(), anon=False, user_id=1)
    events = [ev async for ev in fsm._run_recommend(
        {"scope": "sights", "intent": "recommend"}, None, ""
    )]
    names = [e["event"] for e in events]
    assert "plan" not in names
    states = [e["data"].get("state") for e in events if e["event"] == "state"]
    assert "SOLVE" not in states


@pytest.mark.asyncio
async def test_recommend_only_uses_fixed_event_names() -> None:
    """不新增 SSE 事件名（项目铁律：固定 11 种）。"""
    allowed = {"state", "slots", "ask", "locale", "tool", "plan", "conflict",
               "explain_delta", "warning", "done", "error"}
    fsm = AgentFSM(None, _Conv(), anon=False, user_id=1)
    events = [ev async for ev in fsm._run_recommend(
        {"scope": "sights", "intent": "recommend"}, None, ""
    )]
    for ev in events:
        assert ev["event"] in allowed, f"出现了契约外事件名: {ev['event']}"
