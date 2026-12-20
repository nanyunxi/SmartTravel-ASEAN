"""会话保留键持久化测试（2026-12-20 修真实死循环）。

**真实缺陷**：用户回答「09:00」后，系统无限重复追问「几点出发？」，
附带「理解可能不准」黄条，用户无法继续（实测连续 3 次答同一句）。

根因（分两层）
--------------
1. `Conversation.slots` 是 **JSONB 列且没有 `MutableDict` 包装**，
   SQLAlchemy 追踪不到字典的**原地修改**。原代码到处是：
       raw["_awaiting_ask"] = slot
       self.conv.slots = raw      # ← 同一对象引用，不生成 UPDATE
   于是 `_awaiting_ask` 永远不落库 → 下一轮 `_pending_ask_slot()` 返回 None
   → `apply_bare_answer` 不被调用 → `provided` 为空 → `start_time` 进不了
   confirmed → 死循环。
   对比 `_save_slots` 用的是 `self.conv.slots = merged`（**新字典**），
   所以走它的 `_confirmed` 看起来正常，走原地修改的键全部丢失。

2. `apply_bare_answer` 只认纯数字，不认 `09:00` 这种带冒号的时刻格式。

3. 「就按这个生成」只在 confirm/add_more 追问下被识别；在附加项追问
   （meal_pref 等）下被判成"没听懂"，用户无法脱身。
"""
from __future__ import annotations

import os

os.environ.setdefault("APP_SECRET", "test-secret-32-bytes-long-enough")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

from app.agent import slot_policy  # noqa: E402
from app.agent.fsm import AgentFSM, apply_bare_answer  # noqa: E402
from app.schemas.slots import OriginIn, SlotsIn  # noqa: E402


class _Conv:
    """最小会话桩：`slots` 是普通 dict，可观察赋值行为。"""

    id = 1

    def __init__(self, slots=None):
        self.slots = slots if slots is not None else {}
        self.ask_round = 0


def _fsm(conv=None) -> AgentFSM:
    return AgentFSM(None, conv or _Conv(), anon=False, user_id=None, guest_id="g")


def _base() -> SlotsIn:
    return SlotsIn(
        locale="zh-CN", days=2,
        origin=OriginIn(name="桂林市中心", lat=25.274, lng=110.296),
        party={"adults": 2, "elders": 0, "children": 0},
    )


# ---------------- 缺陷 1：JSONB 原地修改不落库 ----------------

def test_patch_slots_assigns_new_dict() -> None:
    """**核心断言**：`_patch_slots` 必须赋**新字典**，不能复用同一引用。

    复用引用时 SQLAlchemy 认为没有变化，不生成 UPDATE（JSONB 非 MutableDict）。
    """
    conv = _Conv({"locale": "zh-CN", "days": 2})
    old_ref = conv.slots
    _fsm(conv)._patch_slots(_awaiting_ask="start_time")
    assert conv.slots is not old_ref, "必须赋新字典，否则 SQLAlchemy 追踪不到变更"
    assert conv.slots["_awaiting_ask"] == "start_time"
    assert conv.slots["days"] == 2, "原有键必须保留"


def test_save_awaiting_ask_persists() -> None:
    conv = _Conv({"locale": "zh-CN"})
    old_ref = conv.slots
    _fsm(conv)._save_awaiting_ask("start_time")
    assert conv.slots is not old_ref
    assert conv.slots["_awaiting_ask"] == "start_time"


def test_clear_awaiting_ask_persists() -> None:
    conv = _Conv({"locale": "zh-CN", "_awaiting_ask": "start_time"})
    old_ref = conv.slots
    _fsm(conv)._clear_awaiting_ask()
    assert conv.slots is not old_ref, "清除也必须赋新字典，否则不落库"
    assert "_awaiting_ask" not in conv.slots


def test_save_confirmed_persists() -> None:
    conv = _Conv({"locale": "zh-CN"})
    old_ref = conv.slots
    _fsm(conv)._save_confirmed({"days", "origin"})
    assert conv.slots is not old_ref
    assert sorted(conv.slots["_confirmed"]) == ["days", "origin"]


def test_mark_assumed_persists() -> None:
    conv = _Conv({"locale": "zh-CN"})
    old_ref = conv.slots
    _fsm(conv)._mark_assumed("start_time")
    assert conv.slots is not old_ref
    assert "start_time" in conv.slots["_assumed"]


def test_ask_round_bump_persists() -> None:
    conv = _Conv({"locale": "zh-CN"})
    old_ref = conv.slots
    _fsm(conv)._ask_round_for_bump("days")
    assert conv.slots is not old_ref
    assert conv.slots["_ask_counts"]["days"] >= 1


def test_awaiting_ask_survives_new_instance() -> None:
    """落库后新实例（下一轮请求）必须能读到。"""
    conv = _Conv({"locale": "zh-CN"})
    _fsm(conv)._save_awaiting_ask("start_time")
    assert _fsm(conv)._pending_ask_slot() == "start_time"


# ---------------- 缺陷 2：HH:MM 格式 ----------------

def test_bare_answer_accepts_hhmm() -> None:
    """「09:00」这种时刻格式必须被识别（原先只认纯数字 → 死循环）。"""
    for text, expect in (
        ("09:00", "09:00"), ("9:30", "09:30"), ("21:45", "21:45"),
        ("９：００", "09:00"),
    ):
        s = SlotsIn(locale="zh-CN")
        assert apply_bare_answer(s, text, "start_time") is True, text
        assert s.start_time == expect, text


def test_bare_answer_rejects_invalid_time() -> None:
    for text in ("25:00", "09:99", "abc"):
        s = SlotsIn(locale="zh-CN")
        assert apply_bare_answer(s, text, "start_time") is False, text


def test_bare_answer_still_handles_plain_numbers() -> None:
    """原有裸数字行为不能坏。"""
    s = SlotsIn(locale="zh-CN")
    assert apply_bare_answer(s, "3", "days") is True
    assert s.days == 3
    s2 = SlotsIn(locale="zh-CN")
    assert apply_bare_answer(s2, "9", "start_time") is True
    assert s2.start_time == "09:00"


# ---------------- 缺陷 3：附加项追问下的确认语 ----------------

def test_askable_extra_covers_additional_slots() -> None:
    """附加项集合必须包含 meal_pref（用户说「就按这个生成」时要能脱身）。"""
    assert "meal_pref" in slot_policy.ASKABLE_EXTRA
    assert "start_time" in slot_policy.ASKABLE_EXTRA


def test_assumed_extra_is_subset_of_askable() -> None:
    assert set(slot_policy.ASSUMED_EXTRA) <= set(slot_policy.ASKABLE_EXTRA)
