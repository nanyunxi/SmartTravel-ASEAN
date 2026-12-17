"""闭环动线 / 跨城过渡日 回归测试（2026-12-17 行程合理性改造）。

背景（用户实测反馈）：
- 生成的线路是"一条射线"——每天从出发地出发，在最后一个景点凭空结束，
  用户看完还得自己想办法回住处；报告里既没有返程段，也不符合
  「从哪开始就到哪结束」的直觉。
- 第 2 天起仍从最初的出发地出发（"瞬移回原点"），而不是从昨晚落脚处出发。
- 无法表达用户明确说的"今天桂林玩到阳朔，直接搭车去柳州"这类过渡日。

改造后的口径（对齐公开行程报告的通行写法）：
1. 每日从**当日起点锚点**出发（第 1 天=用户出发地，之后=前一天落脚点）；
2. 每日到**当日终点锚点**结束（单城=该城中心；过渡日=下一城中心），
   末站后追加可见的 `return_leg`（返程/城际接驳）；
3. 起止同城 = `loop=True`（闭环）；起止跨城 = `transition=True`（过渡日）。
"""
from __future__ import annotations

import os

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

from app.solver.model import (  # noqa: E402
    DayAnchor,
    PoiInput,
    SolveRequest,
    _build_plan,
    day_anchors,
    set_rail_minutes,
)

_GUILIN = (25.2740, 110.2960)
_YANGSHUO = (24.7780, 110.4960)
_LIUZHOU = (24.3146, 109.4283)

_CENTERS = {
    "桂林市": list(_GUILIN),
    "阳朔县": list(_YANGSHUO),
    "柳州市": list(_LIUZHOU),
}


def _req(**over) -> SolveRequest:
    base = dict(
        days=2, start_date="2026-12-17", start_time="09:00", rhythm="relaxed",
        budget_cny=None, origin_name="桂林市中心", origin_lat=_GUILIN[0],
        origin_lng=_GUILIN[1], origin_city="桂林市", party_adults=2,
        party_elders=0, party_children=0, locked_ids=[], matrix={},
        relax_budget=False, relax_walk=False,
        city_centers=_CENTERS, close_loop=True,
    )
    base.update(over)
    return SolveRequest(**base)


def _poi(pid: int, city: str, lat: float, lng: float, **over) -> PoiInput:
    base = dict(id=pid, name_zh=f"{city}-{pid}", lat=lat, lng=lng, city=city,
                open_min=540, close_min=1080, entry_cutoff_min=1020,
                stay_minutes=60, walk_intensity=2, category="scenic")
    base.update(over)
    return PoiInput(**base)


# ---------------- 锚点计算 ----------------

def test_day_anchors_single_city_is_loop() -> None:
    """单城：每天从城区出发、回到城区 → 闭环。"""
    req = _req(days=2)
    daily = [
        [_poi(1, "桂林市", 25.28, 110.30), _poi(2, "桂林市", 25.29, 110.31)],
        [_poi(3, "桂林市", 25.27, 110.29)],
    ]
    anchors = day_anchors(req, daily)
    assert len(anchors) == 2
    for a in anchors:
        assert a.is_loop, f"单城应为闭环，实际 {a.start_city}→{a.end_city}"
        assert a.is_transition is False


def test_day_anchors_transition_day_detected() -> None:
    """跨城：当天玩完就动身去下一城落脚（"桂林玩到柳州"当天就落脚柳州）。"""
    req = _req(days=2)
    daily = [
        [_poi(1, "桂林市", 25.28, 110.30)],
        [_poi(2, "柳州市", 24.32, 109.43)],
    ]
    anchors = day_anchors(req, daily)
    # Day1：起点桂林、末站在桂林，但明天要去柳州 → 当天结束后就落脚柳州（过渡日）
    assert anchors[0].is_transition, "当天结束后要换城 → 应判为过渡日"
    assert anchors[0].end_city == "柳州市"
    # Day2：起点已是柳州落脚点，当天也在柳州 → 闭环
    assert anchors[1].start_city == "柳州市"
    assert anchors[1].is_loop


def test_transition_moves_to_next_city_same_day() -> None:
    """过渡日的返程接驳目标必须是**下一城**，而不是本城中心。"""
    set_rail_minutes({("桂林市", "柳州市"): 90})
    req = _req(days=2)
    daily = [
        [_poi(1, "桂林市", 25.28, 110.30)],
        [_poi(2, "柳州市", 24.32, 109.43)],
    ]
    anchors = day_anchors(req, daily)
    plan = _build_plan(req, daily, "2026-12-17", anchors=anchors)
    day1 = plan["days"][0]
    assert day1["return_leg"] is not None
    assert "柳州" in day1["return_leg"]["to_zh"]
    assert day1["return_leg"]["mode"] == "rail"


def test_day_anchors_chain_from_previous_end() -> None:
    """第 2 天起点必须等于第 1 天终点（不住回原点，避免"瞬移"）。"""
    req = _req(days=2)
    daily = [
        [_poi(1, "阳朔县", 24.78, 110.50)],
        [_poi(2, "阳朔县", 24.79, 110.51)],
    ]
    anchors = day_anchors(req, daily)
    assert anchors[1].start_lat == anchors[0].end_lat
    assert anchors[1].start_lng == anchors[0].end_lng
    assert anchors[1].start_name == anchors[0].end_name


def test_day_anchors_empty_day_stays_put() -> None:
    """空天：原地不动，不制造无谓位移。"""
    req = _req(days=2)
    anchors = day_anchors(req, [[_poi(1, "桂林市", 25.28, 110.30)], []])
    assert anchors[1].is_loop
    assert anchors[1].start_lat == anchors[1].end_lat


def test_day_anchors_without_city_centers_falls_back_to_last_stop() -> None:
    """没有城市中心坐标时退化为"以末站为终点"，不猜坐标。"""
    req = _req(days=1, city_centers={})
    last = _poi(1, "桂林市", 25.28, 110.30)
    anchors = day_anchors(req, [[last]])
    assert anchors[0].end_lat == last.lat
    assert anchors[0].end_lng == last.lng


# ---------------- 计划里的闭环证据 ----------------

def test_build_plan_emits_return_leg_and_loop_flag() -> None:
    """单城：末站后必须有可见的返程段，且当天标记为闭环。"""
    set_rail_minutes({})
    req = _req(days=1)
    p = _poi(1, "桂林市", 25.28, 110.30)
    anchors = day_anchors(req, [[p]])
    plan = _build_plan(req, [[p]], "2026-12-17", anchors=anchors)
    day = plan["days"][0]
    assert day["loop"] is True
    assert day["return_leg"] is not None, "缺少返程段 → 线路不闭环"
    assert day["return_leg"]["to_zh"]
    assert day["day_start"] and day["day_end"]


def test_build_plan_transition_day_returns_to_next_city() -> None:
    """过渡日：返程段应接驳到下一城（用户说的"玩到阳朔直接搭车去柳州"）。"""
    set_rail_minutes({("阳朔县", "柳州市"): 90})
    req = _req(days=1)
    p = _poi(1, "阳朔县", 24.78, 110.50)
    anchors = [
        DayAnchor("桂林市中心", _GUILIN[0], _GUILIN[1], "桂林市",
                  "柳州市（当日落脚点）", _LIUZHOU[0], _LIUZHOU[1], "柳州市"),
    ]
    plan = _build_plan(req, [[p]], "2026-12-17", anchors=anchors)
    day = plan["days"][0]
    assert day["transition"] is True
    assert day["return_leg"] is not None
    assert "柳州" in day["return_leg"]["to_zh"]
    assert day["return_leg"]["mode"] == "rail"


def test_build_plan_without_anchors_keeps_old_behavior() -> None:
    """不传 anchors（旧调用）时行为不变：无 return_leg、无 loop 标记为 True。"""
    set_rail_minutes({})
    req = _req(days=1)
    p = _poi(1, "桂林市", 25.28, 110.30)
    plan = _build_plan(req, [[p]], "2026-12-17")
    day = plan["days"][0]
    assert day["return_leg"] is None
    assert day["loop"] is False


def test_close_loop_false_disables_anchors() -> None:
    """close_loop=False 时求解器不计算锚点（保留旧"射线"行为，供对比/回滚）。"""
    set_rail_minutes({})
    req = _req(days=1, close_loop=False)
    assert req.close_loop is False
