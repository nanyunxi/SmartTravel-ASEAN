"""行程对象决策四态（移植自 DSA 的子句级资格判定）。

核心要验证的是**子句级**而非整句级：
- 「不要桂林，去阳朔」→ 桂林被否定、阳朔是肯定 → confirm(阳朔)，不是整体作废
- 「如果去桂林呢」→ uncertain → clarify，不能当成确认
- 「桂林和阳朔怎么选」→ compare，不能隐式二选一
- 「桂林、阳朔」→ 两个并列无比较词 → **multi-destination confirm**（不再 clarify）：
  用户已经说清「都想去」，回「请先说先去哪个」等于不听话
- 「从桂林出发去阳朔」→ 出发地 + 目的地，不是二选一
"""
from __future__ import annotations

import os

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import pytest  # noqa: E402

from app.agent.trip_object_decision import decide_trip_object  # noqa: E402

# ---------------- 核心：子句级否定 ----------------


def test_deny_one_confirm_other() -> None:
    """「不要桂林，去阳朔」→ confirm(阳朔)，不是整体作废。

    这是移植 DSA 子句级判定的首要理由：
    现有 IntentRouter 的整句 DECLINE_PATTERN 会把这句整体作废，
    用户明明说了想去阳朔却得不到响应。
    """
    d = decide_trip_object("不要桂林，去阳朔")
    assert d.kind == "confirm", f"应确认阳朔，实际 {d.kind}"
    assert d.target is not None
    assert "阳朔" in d.target.raw or d.target.canonical.endswith("阳朔县")


def test_deny_only_clarifies() -> None:
    """只说了「不要桂林」→ 没有新目标 → clarify（追问）。"""
    d = decide_trip_object("不要桂林")
    assert d.kind == "clarify"
    assert d.clarify_reason == "notSpecified"


# ---------------- 假设 / 引用语气 ----------------


@pytest.mark.parametrize("text", [
    "如果去桂林呢",
    "假如去南宁",
    "要不要去北海",
    "他说想去柳州",
    "听说桂林不错",
])
def test_uncertain_does_not_confirm(text) -> None:
    """假设/引用语气不能当成确认。"""
    d = decide_trip_object(text)
    assert d.kind == "clarify", f"{text} 应判 clarify，实际 {d.kind}"
    assert d.clarify_reason == "uncertain"


# ---------------- 显式比较 ----------------


@pytest.mark.parametrize("text", [
    "桂林和阳朔怎么选",
    "桂林还是南宁",
    "桂林和北海哪个好",
    "桂林与柳州对比",
])
def test_explicit_comparison(text) -> None:
    """有比较词且 >=2 个对象 → compare。"""
    d = decide_trip_object(text)
    assert d.kind == "compare", f"{text} 应判 compare，实际 {d.kind}"
    assert len(d.participants) >= 2


def test_two_places_without_comparison_is_multi_destination() -> None:
    """「桂林、阳朔」两个并列但无比较词 → 多目的地 confirm（**不再 clarify**）。

    旧行为是 clarify(ambiguous)「请先告诉我先去哪个」。用户实测反馈：
    这句已经表达了完整需求，再问一遍就是「必须按固定格式说」。
    现在判 confirm + participants，由 fsm 写成 destination 列表。
    """
    d = decide_trip_object("桂林、阳朔")
    assert d.kind == "confirm"
    assert d.target is None
    assert [p.canonical for p in d.participants] == ["桂林市", "阳朔"]


@pytest.mark.parametrize("text", [
    "桂林和阳朔都想去",
    "我想去桂林和阳朔玩两天",
    "桂林、阳朔都想去",
])
def test_multi_destination_phrasings(text) -> None:
    """并列「都想去」的各种说法都应是多目的地，不是澄清。"""
    d = decide_trip_object(text)
    assert d.kind == "confirm", f"{text} → {d.kind}"
    assert len(d.participants) >= 2


# ---------------- 出发地 + 目的地 ----------------


@pytest.mark.parametrize("text,origin,dest", [
    ("从桂林出发去阳朔", "桂林市", "阳朔"),
    ("从桂林市出发，去阳朔玩两天", "桂林市", "阳朔"),
    ("桂林出发去北海", "桂林市", "北海市"),
])
def test_origin_and_destination_not_ambiguous(text, origin, dest) -> None:
    """「从 X 出发去 Y」是角色区分，不是二选一（任务 2.1）。

    旧行为：两个城市 → ambiguous → 固定澄清，用户明明说清了出发地和目的地。
    """
    d = decide_trip_object(text)
    assert d.kind == "confirm", f"{text} 应 confirm，实际 {d.kind}"
    assert d.target is not None and d.target.canonical == dest
    assert d.origin_target is not None and d.origin_target.canonical == origin


def test_origin_only_does_not_set_destination() -> None:
    """只说「从桂林出发」→ 不把出发地当目的地（maintain + origin）。"""
    d = decide_trip_object("从桂林出发")
    assert d.kind == "maintain"
    assert d.origin_target is not None
    assert d.origin_target.canonical == "桂林市"


# ---------------- 景区别名（扩大词表） ----------------


@pytest.mark.parametrize("text,expect_city", [
    ("去漓江玩", "桂林市"),
    ("想去独秀峰", "桂林市"),
    ("去涠洲岛住两天", "北海市"),
    ("南宁青秀山怎么玩", "南宁市"),
])
def test_scenic_alias_is_recognised(text, expect_city) -> None:
    """景区级地名不再「不认识」：别名表让它们落到所属城市（任务 2.4）。"""
    from app.agent.trip_object_decision import city_of_place

    d = decide_trip_object(text)
    assert d.kind == "confirm", f"{text} 应 confirm，实际 {d.kind}"
    assert d.target is not None
    assert city_of_place(d.target.canonical) == expect_city


# ---------------- 正常确认 ----------------


@pytest.mark.parametrize("text,expect", [
    ("去桂林", "桂林市"),
    ("我想去南宁", "南宁市"),
    ("改成北海", "北海市"),
    ("桂林", "桂林市"),
])
def test_confirm_single_target(text, expect) -> None:
    d = decide_trip_object(text)
    assert d.kind == "confirm", f"{text} → {d.kind}"
    assert d.target is not None
    assert d.target.canonical == expect


def test_changes_target_flag() -> None:
    """从桂林改成阳朔 → changes_target=True（触发清理旧状态）。"""
    d = decide_trip_object("改成北海", current_destination=["桂林市"])
    assert d.kind == "confirm"
    assert d.changes_target is True


def test_same_target_not_changed() -> None:
    """重复说同一个城市 → changes_target=False。"""
    d = decide_trip_object("去桂林", current_destination=["桂林市"])
    assert d.kind == "confirm"
    assert d.changes_target is False


# ---------------- 住宿 / 用餐意图 ----------------


def test_lodging_intent() -> None:
    """「住阳朔」→ intent=lodging，目标是住宿区域。"""
    d = decide_trip_object("住阳朔")
    assert d.intent == "lodging"
    assert d.kind == "confirm"
    assert d.target is not None
    assert d.target.kind == "lodging"
    assert d.target.canonical == "阳朔县"


def test_meal_intent() -> None:
    """「想吃本地菜」→ intent=meal，维持当前对象。"""
    d = decide_trip_object("想吃本地菜")
    assert d.intent == "meal"
    assert d.kind == "maintain"


# ---------------- 边界 ----------------


def test_no_mention_maintains() -> None:
    """没提任何对象 → maintain（不打断正常抽取流程）。"""
    d = decide_trip_object("玩两天")
    assert d.kind == "maintain"


def test_empty_maintains() -> None:
    assert decide_trip_object("").kind == "maintain"
    assert decide_trip_object("   ").kind == "maintain"


def test_station_is_not_city() -> None:
    """「桂林北站」是站点不是城市 → 不算城市提及。"""
    d = decide_trip_object("从桂林北站出发")
    # 不应把"桂林北站"当成目的地确认
    assert d.kind in ("maintain", "clarify"), f"实际 {d.kind}"


def test_unknown_city_not_guessed() -> None:
    """不认识的城市名不猜。"""
    d = decide_trip_object("去火星")
    assert d.kind == "maintain"


def test_clause_qualifications_recorded() -> None:
    """判定过程要留下证据（便于排查为什么判成某个态）。

    canonical 保留用户原话：说「阳朔」就是「阳朔」，不归并成「桂林市」。
    归并会让两个不同目的地撞成同一个 key，判定被覆盖（曾经的 bug）。
    """
    d = decide_trip_object("不要桂林，去阳朔")
    assert d.clause_qualifications
    quals = dict(d.clause_qualifications)
    assert quals.get("桂林市") == "denied"
    assert quals.get("阳朔") == "affirmative"


def test_sub_city_keeps_own_identity() -> None:
    """阳朔与桂林是两个不同目的地，不能被归并成同一个。"""
    d = decide_trip_object("不要桂林，去阳朔")
    assert d.target is not None
    assert d.target.canonical == "阳朔"
    assert d.target.canonical != "桂林市"


def test_resolve_place_yangshuo_uses_county_center() -> None:
    """「阳朔」解析到阳朔县中心，不是桂林市中心（差 60 公里）。

    「阳朔」在住宿区域表里（「阳朔县」去后缀 = 「阳朔」），所以第 1 步就命中，
    返回的是阳朔县片区中心——这正是用户说「去阳朔」时期待的位置。
    关键是**不能**解析成桂林市中心（25.27, 110.30），那离阳朔 60 多公里。
    """
    from app.agent.trip_object_decision import resolve_place

    hit = resolve_place("阳朔")
    assert hit is not None
    _place, lat, lng, label = hit
    assert "阳朔" in label
    assert 24.7 < lat < 24.9, f"应是阳朔纬度(~24.78)，实际 {lat}"


def test_resolve_place_guilin_uses_city_center() -> None:
    from app.agent.trip_object_decision import resolve_place

    hit = resolve_place("桂林")
    assert hit is not None
    assert hit[0] == "桂林市"
    assert "桂林" in hit[3]


def test_resolve_place_unknown_returns_none() -> None:
    from app.agent.trip_object_decision import resolve_place

    assert resolve_place("火星") is None
    assert resolve_place("") is None
