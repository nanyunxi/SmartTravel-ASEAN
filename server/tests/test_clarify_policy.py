"""依赖追问测试（产品化改造 任务3）。

原则：
- 只在「缺失会阻塞求解或显著改变结果」或「存在冲突/指代不明」时追问；
- 能从槽位或记忆推断的不问；
- 一次只问一个；已在等同一项的不重复问。
"""
from __future__ import annotations

import os

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import pytest  # noqa: E402

from app.agent.clarify_policy import (  # noqa: E402
    REASON_AMBIGUOUS_REF,
    REASON_MISSING_ABILITY,
    REASON_MISSING_DATE,
    REASON_SAME_CITY,
    infer_from_memory,
    needs_clarify,
)

# ---------------- 缺日期 ----------------

@pytest.mark.parametrize("text", [
    "下午三点出发",
    "我下午3点出发",
    "上午出发去阳朔",
    "明天下午三点出发",   # 有日期 → 不该问
])
def test_time_only_trigger(text) -> None:
    d = needs_clarify(text)
    if "明天" in text:
        assert d.should_ask is False
    else:
        assert d.should_ask is True
        assert d.slot == "start_date"
        assert d.reason == REASON_MISSING_DATE


def test_date_given_no_ask() -> None:
    for text in ("12月20日下午三点出发", "2026-12-20 上午出发", "下周六下午出发", "tomorrow at 3pm"):
        d = needs_clarify(text)
        assert d.should_ask is False, text


def test_slot_start_date_suppresses_ask() -> None:
    """槽位里已有 start_date → 不再问。"""
    d = needs_clarify("下午三点出发", slots={"start_date": "2026-12-20"})
    assert d.should_ask is False


def test_pending_same_slot_not_reasked() -> None:
    """已在等日期回答 → 不重复问。"""
    d = needs_clarify("下午三点出发", pending_ask="start_date")
    assert d.should_ask is False


# ---------------- 缺行动能力 ----------------

@pytest.mark.parametrize("text", [
    "带老人去阳朔",
    "和父母一起去桂林",
    "带孩子玩两天",
    "with my parents",
])
def test_ability_trigger(text) -> None:
    d = needs_clarify(text)
    assert d.should_ask is True, text
    assert d.slot == "strength"
    assert d.reason == REASON_MISSING_ABILITY


def test_ability_given_no_ask() -> None:
    for text in ("带老人，能走一两个小时", "和父母去，需要无障碍", "带娃，走不远"):
        d = needs_clarify(text)
        assert d.should_ask is False, text


def test_strength_slot_suppresses_ask() -> None:
    d = needs_clarify("带老人去", slots={"strength": "weak"})
    assert d.should_ask is False


# ---------------- 同城冲突 ----------------

def test_same_city_conflict() -> None:
    d = needs_clarify("从桂林去桂林玩")
    assert d.should_ask is True
    assert d.reason == REASON_SAME_CITY


def test_different_city_no_conflict() -> None:
    d = needs_clarify("从桂林去阳朔玩")
    assert d.reason != REASON_SAME_CITY


# ---------------- 指代不明 ----------------

def test_anaphora_without_context() -> None:
    d = needs_clarify("那边怎么样", has_context_place=False)
    assert d.should_ask is True
    assert d.reason == REASON_AMBIGUOUS_REF


def test_anaphora_with_context_no_ask() -> None:
    d = needs_clarify("那边怎么样", has_context_place=True)
    assert d.reason != REASON_AMBIGUOUS_REF


# ---------------- 不该问的场景 ----------------

@pytest.mark.parametrize("text", [
    "西街几点开门",
    "帮我排个桂林三天行程",
    "遇龙河竹筏多少钱",
    "",
])
def test_neutral_text_no_ask(text) -> None:
    d = needs_clarify(text)
    assert d.should_ask is False, text


# ---------------- 从记忆推断 ----------------

def test_infer_rhythm_from_memory() -> None:
    assert infer_from_memory("[偏好] 偏好慢节奏", "rhythm") == "relaxed"
    assert infer_from_memory("[偏好] 偏好紧凑", "rhythm") == "intensive"


def test_infer_party_from_memory() -> None:
    got = infer_from_memory("[约束] 同行有老人，行动能力受限", "party")
    assert got is not None and got["elders"] == 1


def test_infer_diet_from_memory() -> None:
    assert "no_spicy" in (infer_from_memory("[偏好] 不吃辣", "diet") or [])


def test_infer_returns_none_for_unknown() -> None:
    assert infer_from_memory("", "rhythm") is None
    assert infer_from_memory("[偏好] 喜欢自然", "rhythm") is None
    assert infer_from_memory("[偏好] 慢节奏", "unknown_slot") is None


def test_infer_strength_from_memory() -> None:
    """记忆写明行动受限/需无障碍 → 行动能力直接推断为 weak，不再重复追问。"""
    assert infer_from_memory("[约束] 同行有老人，行动能力受限", "strength") == "weak"
    assert infer_from_memory("[约束] 行动不便，需无障碍", "strength") == "weak"
    assert infer_from_memory("[偏好] 不吃辣", "strength") is None


def test_trace_shape() -> None:
    d = needs_clarify("下午三点出发")
    trace = d.as_trace()
    assert trace["kind"] == "clarify"
    assert trace["ask"] is True
    assert trace["slot"] == "start_date"
