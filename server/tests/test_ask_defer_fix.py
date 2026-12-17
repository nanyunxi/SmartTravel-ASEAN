"""追问回合的「决定权交给助手」应答不得被推荐意图劫持（实测缺陷回归）。

真实路径：问「几点出发？」→ 用户答「还没定，你推荐」
  旧行为：命中 RECOMMEND_SIGNALS → 弹出景点推荐卡 + 又问城市，追问上下文丢失；
          再答「按你推荐的来」仍重复推同一份，用户被卡在推荐流里出不来。
  期望：留在当前追问，按「问一次可跳过」采用默认值，继续往下走。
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
    def __init__(self, slots):
        self.id = 1
        self.user_id = 1
        self.guest_id = None
        self.title = "x"
        self.ask_round = 0
        self.slots = slots
        self.session_generation = 1
        self.session_state_version = 1
        self.active_state = "ASK"
        self.last_active_at = None


def _slots(**extra):
    base = {
        "locale": "zh-CN",
        "destination": ["桂林市"],
        "days": 2,
        "party": {"adults": 2, "elders": 0, "children": 0},
        "max_cities": 1,
        "_confirmed": ["destination", "days", "party"],
    }
    base.update(extra)
    return base


def test_defer_answer_detected() -> None:
    assert slot_policy.is_defer_answer("还没定，你推荐")
    assert slot_policy.is_defer_answer("你定吧")
    assert not slot_policy.is_defer_answer("推荐桂林必去景点")
    assert not slot_policy.is_defer_answer("帮我排桂林三天的行程")


@pytest.mark.asyncio
async def test_start_time_defer_stays_on_question() -> None:
    conv = _Conv(_slots(_awaiting_ask="start_time"))
    fsm = AgentFSM(None, conv, anon=False, user_id=1)
    events = [ev async for ev in fsm.run({"text": "还没定，你推荐"})]

    asks = [e["data"].get("slot") for e in events if e["event"] == "ask"]
    assert "recommend" not in asks, f"不应进入景点推荐流，实际 ask: {asks}"
    assert "recommend_city" not in asks, "不应追问推荐城市"
    # 采用默认出发时间，继续推进（不再重复问同一项）
    assert conv.slots.get("start_time") == "09:00", f"应记入默认 09:00，实际 {conv.slots.get('start_time')}"
    assert not any(e["event"] == "warning" and e["data"].get("code") == "UNDERSTANDING_UNCERTAIN"
                   for e in events), "交决定权不算没听懂，不应弹理解不准"


@pytest.mark.asyncio
async def test_explicit_recommend_still_works() -> None:
    """明确要推荐时仍走推荐流（不能把正常入口一并挡掉）。"""
    conv = _Conv(_slots())
    fsm = AgentFSM(None, conv, anon=False, user_id=1)
    events = [ev async for ev in fsm.run({"text": "推荐桂林必去景点"})]
    asks = [e["data"].get("slot") for e in events if e["event"] == "ask"]
    assert "recommend" in asks, f"明确要推荐时应出推荐卡，实际 ask: {asks}"
