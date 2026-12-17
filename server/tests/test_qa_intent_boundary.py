"""问答轨真实体验边界：口语票务问法 / 事实闲聊与规划输入的分流。

这些是模拟用户实测时发现的误判，修一次就要有回归测试守住：
- 「兴坪要票不」原先判成 general_chat（空 kind）→ 掉进排程链路，不动 FAQ；
- 「预算三百，带老人」原先因含「带老人」被判 plan_chitchat → 规划输入被问答轨吞掉；
- 「西街适合老人吗」是 FAQ 问法，不能因为「老人」是兴趣偏好而被误排除。
"""
from __future__ import annotations

import os

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

from app.agent.intent_router import IntentRouter  # noqa: E402


def test_colloquial_ticket_question_is_fact_query() -> None:
    r = IntentRouter().resolve("兴坪要票不")
    assert r.intent == "fact_query", "口语票务问法必须进问答轨，不能掉进排程"


def test_faq_with_elder_word_stays_plan_chitchat() -> None:
    r = IntentRouter().resolve("西街适合老人吗")
    assert r.intent == "general_chat"
    assert r.payload.get("kind") == "plan_chitchat", "台账属性询问应走问答轨"


def test_planning_input_with_elder_word_is_not_qa() -> None:
    r = IntentRouter().resolve("预算三百，带老人")
    assert r.payload.get("kind") != "plan_chitchat", "带数值预算是规划输入，不能被问答轨吞掉"


def test_plain_place_answer_is_not_qa() -> None:
    # 用户答追问「想去哪个城市」时只说地名，必须继续走规划链路写槽位。
    for text in ("阳朔", "兴坪", "桂林"):
        r = IntentRouter().resolve(text)
        assert r.intent == "general_chat" and not r.payload.get("kind"), f"{text} 不应进问答轨"


# ---------------- 天气/气候类问法必须进问答轨，不能被当成规划请求 ----------------

def test_rainy_season_questions_go_to_qa_track() -> None:
    """「什么时候结束雨季」「什么时候不下雨」是天气/气候问题，
    必须判成 fact_query 进问答轨（ReAct 查天气/联网），
    不能落到 general_chat 被当成规划请求反复追问出发地（实测缺陷）。"""
    for text in ("什么时候结束雨季", "我想知道什么时候不下雨，不下雨我就去",
                 "阳朔什么时候不下雨", "桂林雨季什么时候结束", "明天会下雨吗"):
        r = IntentRouter().resolve(text)
        assert r.intent == "fact_query", f"{text} 应进问答轨，实际 {r.intent}"


def test_rainy_season_rule_routes_to_weather() -> None:
    """qa_router 规则把雨季/不下雨判成 weather，而非 fact_hours。"""
    from app.agent import qa_router

    assert qa_router._rule_route("什么时候结束雨季") == "weather"
    assert qa_router._rule_route("我想知道什么时候不下雨") == "weather"
    # 营业时间问法仍走 fact_hours（没有被误伤）
    assert qa_router._rule_route("西街几点开门") == "fact_hours"
