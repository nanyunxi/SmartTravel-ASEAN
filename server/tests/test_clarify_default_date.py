"""依赖追问闸门的真实缺陷回归（2026-12-20）。

**真实缺陷**：用户说「从桂林出发玩2天，两个大人，下午三点出发」——
明确给了**时间**但没说**哪天**，系统却**不追问日期**，直接按今天排行程。

根因：`start_date` 缺失时会被默认填成今天（`slot_policy.DEFAULTS`），
而 `_has_date()` 只判断"有没有值"，于是判定"日期已知"→ 不追问。

修法：
1. `_has_date()` 区分「用户明说/确认」与「系统默认填充」；
2. `needs_clarify()` 新增 `assumed_fields` 参数，接收本轮"用了默认值"的字段；
3. FSM 把 `slot_policy.assumed_slots()` 结果传进去。
"""
from __future__ import annotations

import os

os.environ.setdefault("APP_SECRET", "test-secret-32-bytes-long-enough")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

from app.agent.clarify_policy import REASON_MISSING_DATE, needs_clarify  # noqa: E402


def _slots(**over) -> dict:
    base = {
        "locale": "zh-CN",
        "days": 2,
        "origin": {"name": "桂林市中心", "lat": 25.274, "lng": 110.296},
        "party": {"adults": 2, "elders": 0, "children": 0},
        "start_time": "15:00",
        "start_date": "2026-12-20",   # 系统默认填的今天
        "_confirmed": ["days", "origin", "party"],
    }
    base.update(over)
    return base


TEXT = "从桂林出发玩2天，两个大人，下午三点出发"


# ---------------- 核心回归 ----------------

def test_default_filled_date_still_asks() -> None:
    """**核心断言**：日期是系统默认填的（在 assumed 里）→ 仍要追问。"""
    d = needs_clarify(TEXT, slots=_slots(), assumed_fields=["start_date"])
    assert d.should_ask is True
    assert d.slot == "start_date"
    assert d.reason == REASON_MISSING_DATE


def test_confirmed_date_does_not_ask() -> None:
    """用户明确确认过日期 → 不追问。"""
    d = needs_clarify(TEXT, slots=_slots(_confirmed=["days", "origin", "party", "start_date"]))
    assert d.should_ask is False


def test_text_mentions_date_does_not_ask() -> None:
    """原话里明说日期 → 不追问（最可靠判据）。"""
    d = needs_clarify("明天下午三点出发", slots=_slots(), assumed_fields=["start_date"])
    assert d.should_ask is False


def test_user_provided_date_does_not_ask() -> None:
    """有值且不在 assumed 里 → 视为用户给的，不追问。"""
    d = needs_clarify(TEXT, slots=_slots(), assumed_fields=[])
    assert d.should_ask is False


def test_no_date_value_asks() -> None:
    """完全没有日期值 → 追问。"""
    d = needs_clarify(TEXT, slots=_slots(start_date=None), assumed_fields=[])
    assert d.should_ask is True
    assert d.slot == "start_date"


# ---------------- 不误伤 ----------------

def test_time_not_mentioned_no_date_ask() -> None:
    """没说时间也没说日期 → 不因日期追问（那是另一条路径的事）。"""
    d = needs_clarify("从桂林出发玩2天", slots=_slots(start_date=None), assumed_fields=[])
    assert d.slot != "start_date"


def test_assumed_fields_none_safe() -> None:
    """`assumed_fields` 传 None 不能崩。"""
    d = needs_clarify(TEXT, slots=_slots(), assumed_fields=None)
    assert d.slot != "" or d.should_ask is False


def test_assumed_fields_wrong_type_safe() -> None:
    """传入非可迭代对象也不能崩（追问是增强，不能带崩主链）。"""
    d = needs_clarify(TEXT, slots=_slots(), assumed_fields=123)
    assert isinstance(d.should_ask, bool)


# ---------------- 其它追问不受影响 ----------------

def test_strength_still_works() -> None:
    d = needs_clarify("带老人去桂林玩2天两个大人",
                      slots=_slots(start_date="2026-12-20",
                                   _confirmed=["days", "origin", "party", "start_date"]))
    assert d.should_ask is True
    assert d.slot == "strength"


def test_same_city_still_works() -> None:
    d = needs_clarify("从桂林去桂林玩2天两个大人",
                      slots=_slots(_confirmed=["days", "origin", "party", "start_date"]))
    assert d.should_ask is True
