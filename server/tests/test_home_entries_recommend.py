"""首页五入口改造 · 任务 1：让 intent 真正生效。

覆盖：
1. `IntentRouter` 判定推荐意图（recommend）并给出 scope；
2. `PLAN_SIGNALS` 扩充「线路 / 路线」后，线路入口不再被判成闲聊；
3. `fsm` 按 intent 分派：推荐流**不进求解器**（事件序列里没有 SOLVE / plan）；
4. 推荐后答城市能接回排程主链路。

硬约束（提示词 §5）：
- 不新增 SSE 事件名：推荐卡复用 `ask` 事件（slot='recommend'）。
- 事实必须来自 fact_records：本文件用桩件验证「取不到就是 None」，不验证具体数据。
"""
from __future__ import annotations

import os

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import pytest  # noqa: E402

from app.agent.fsm import AgentFSM  # noqa: E402
from app.agent.intent_router import IntentRouter  # noqa: E402
from app.agent.prompts import templates  # noqa: E402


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


# ---------------- 意图判定 ----------------

def test_recommend_intent_for_sights_entry() -> None:
    """首页「景点」入口的预置话术必须判成 recommend，而不是 general_chat。"""
    r = IntentRouter().resolve("推荐桂林必去景点")
    assert r.intent == "recommend"
    assert r.payload["scope"] == "sights"


def test_recommend_scope_detection() -> None:
    router = IntentRouter()
    assert router.resolve("推荐桂林住宿").payload["scope"] == "lodging"
    assert router.resolve("推荐广西美食").payload["scope"] == "food"
    assert router.resolve("推荐桂林文化体验").payload["scope"] == "culture"


def test_route_entry_is_plan_not_chat() -> None:
    """「帮我设计一条广西线路」此前不含任何 PLAN_SIGNALS，会被判成 general_chat。"""
    r = IntentRouter().resolve("帮我设计一条广西线路")
    assert r.intent == "itinerary_plan"


def test_recommend_yields_to_plan_when_planning_words_present() -> None:
    """同时带规划信号时仍走排程：「推荐一条两天线路」是排程，不是清单。"""
    r = IntentRouter().resolve("推荐一条两天线路")
    assert r.intent == "itinerary_plan"


def test_fact_query_still_works() -> None:
    assert IntentRouter().resolve("如意峰门票多少钱").intent == "fact_query"


def test_general_chat_still_works() -> None:
    assert IntentRouter().resolve("你好").intent == "general_chat"


def test_decline_still_works() -> None:
    r = IntentRouter().resolve("算了")
    assert r.intent == "confirmation"
    assert r.declined is True


# ---------------- fsm 分派：推荐流不进求解器 ----------------

@pytest.mark.asyncio
async def test_recommend_flow_does_not_solve(monkeypatch) -> None:
    """结构化 action 走推荐分支：事件序列里没有 SOLVE / plan，也没有 EXTRACT。"""
    from app.services import recommend as rec_svc

    def fake_recommend(db, *, scope="sights", city=None, limit=6, locale="zh-CN"):
        return {"scope": scope, "city": city, "items": [
            {"poi_id": 1, "name": "西街", "open_hours": "全天开放", "ticket": None, "citations": []},
        ]}

    monkeypatch.setattr(rec_svc, "recommend", fake_recommend)

    fsm = AgentFSM(None, _FakeConv(), anon=False, user_id=1)
    events = [ev async for ev in fsm.run(
        {"text": "推荐桂林必去景点", "action": {"intent": "fact_query", "scope": "sights", "city": "guilin"}}
    )]
    names = [e["event"] for e in events]
    states = [e["data"].get("state") for e in events if e["event"] == "state"]

    assert "plan" not in names, f"推荐流不得产生行程：{names}"
    assert "SOLVE" not in states, f"推荐流不得进入求解：{states}"
    assert "EXTRACT" not in states, f"推荐流不走槽位抽取：{states}"
    assert "RETRIEVE" in states
    assert names[-1] == "done"
    assert events[-1]["data"]["awaiting_user"] is True

    # 推荐卡复用 ask 事件（不新增 SSE 事件名）
    asks = [e["data"] for e in events if e["event"] == "ask"]
    rec = next(a for a in asks if a["slot"] == "recommend")
    assert rec["items"][0]["name"] == "西街"
    # 取不到的事实必须是 None，由前端显示「暂无公开数据」，不允许编造
    assert rec["items"][0]["ticket"] is None
    # **已知城市时不再追问城市**（2026-12-22 修）：
    # 本用例传了 city="guilin"，用户已经说了城市，再问一次是噪音。
    # 原断言 `any(a["slot"] == "recommend_city")` 锁的是旧的无条件追问行为。
    assert not any(a["slot"] == "recommend_city" for a in asks), \
        "已知城市时不该再追问城市"


@pytest.mark.asyncio
async def test_recommend_flow_uses_no_new_sse_event_names(monkeypatch) -> None:
    """推荐流只允许用固定 11 种事件名（与 web/src/api/sse.ts 的白名单一致）。"""
    from app.services import recommend as rec_svc

    monkeypatch.setattr(rec_svc, "recommend",
                        lambda db, **kw: {"scope": kw.get("scope", "sights"), "items": []})

    allowed = {"state", "slots", "ask", "locale", "tool", "plan", "conflict",
               "explain_delta", "warning", "done", "error"}
    fsm = AgentFSM(None, _FakeConv(), anon=False, user_id=1)
    events = [ev async for ev in fsm.run(
        {"text": "推荐桂林住宿", "action": {"scope": "lodging", "city": "guilin"}}
    )]
    assert {e["event"] for e in events} <= allowed


@pytest.mark.asyncio
async def test_route_entry_asks_city_first(monkeypatch) -> None:
    """线路入口：先问城市，不立刻追问天数/同行人，也不进求解。"""
    fsm = AgentFSM(None, _FakeConv(), anon=False, user_id=1)
    events = [ev async for ev in fsm.run(
        {"text": "帮我设计一条广西线路", "action": {"intent": "itinerary_plan", "scope": "route"}}
    )]
    names = [e["event"] for e in events]
    assert "plan" not in names
    asks = [e["data"] for e in events if e["event"] == "ask"]
    assert len(asks) == 1
    assert asks[0]["slot"] == "recommend_city"
    assert events[-1]["data"]["awaiting_user"] is True


@pytest.mark.asyncio
async def test_recommend_city_answer_continues_to_planning(monkeypatch) -> None:
    """用户答城市后必须接回排程主链路（验收 #4）。"""
    fsm = AgentFSM(None, _FakeConv(), anon=False, user_id=1)
    events = [ev async for ev in fsm._apply_choice_and_continue(
        {"slot": "recommend_city", "value": ["桂林市"]}
    )]
    # 写入 destination 后回到主链路：要么继续追问，要么出确认卡
    assert fsm.conv.slots["destination"] == ["桂林市"]
    assert events, "答城市后必须有后续事件"
    assert events[-1]["event"] == "done"


@pytest.mark.asyncio
async def test_recommend_city_rejects_unknown_city() -> None:
    fsm = AgentFSM(None, _FakeConv(), anon=False, user_id=1)
    events = [ev async for ev in fsm._apply_choice_and_continue(
        {"slot": "recommend_city", "value": ["不存在的城市"]}
    )]
    assert events[0]["event"] == "error"
    assert events[0]["data"]["code"] == "VALIDATION_ERROR"


# ---------------- 模板 ----------------

def test_recommend_templates_in_both_locales() -> None:
    for key in ("recommend.sights.title", "recommend.culture.title",
                "recommend.lodging.title", "recommend.food.title", "recommend.askCity"):
        assert templates.has_template(key, "en"), f"en 缺 {key}"
        assert templates.has_template(key, "vi-VN"), f"vi 缺 {key}"
    assert set(templates.template_keys("en")) == set(templates.template_keys("vi-VN"))
