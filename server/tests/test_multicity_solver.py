"""多城排程的求解器回归（本次改造修复的 3 个真实缺陷）。

1. 跨城时长：桂林→南宁按城市内公交速度估算会得到 1598 分钟（26 小时），
   行程直接不可行。必须走 `rail_minutes`（fact_records 的 transfer 类事实）。
2. 步行约束口径：`walk_cb` 原先只算接驳步行、不算站内步行，
   而校验器两者都算 → 求解器认为步行 0、约束形同虚设 → 校验器判 WALK_CAP_EXCEEDED。
3. 时间窗：`_build_plan` 按顺序重算时刻，不读求解器的 CumulVar，
   必须自己再判一次「离开 ≤ 停止入场」，否则计划违规。
4. 多城分天：`split_days` 原先按离出发地距离顺序填桶，
   离得近的城市会占满所有天，另一城一个点都用不上。
"""
from __future__ import annotations

import os

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import pytest  # noqa: E402

from app.solver.model import (  # noqa: E402
    CROSS_CITY_NO_RAIL_MIN,
    PoiInput,
    SolveRequest,
    _build_plan,
    _walk_of,
    rail_transfer_minutes,
    set_rail_minutes,
    split_days,
    travel_minutes,
)


def _req(**over) -> SolveRequest:
    base = dict(
        days=2, start_date="2026-12-12", start_time="09:00", rhythm="relaxed",
        budget_cny=None, origin_name="桂林北站", origin_lat=25.329, origin_lng=110.302,
        origin_city="桂林市", party_adults=2, party_elders=0, party_children=0,
        locked_ids=[], matrix={}, relax_budget=False, relax_walk=False,
    )
    base.update(over)
    return SolveRequest(**base)


def _poi(pid: int, city: str, lat: float, lng: float, **over) -> PoiInput:
    base = dict(id=pid, name_zh=f"{city}-{pid}", lat=lat, lng=lng, city=city,
                open_min=540, close_min=1080, entry_cutoff_min=1020,
                stay_minutes=60, walk_intensity=2, category="scenic")
    base.update(over)
    return PoiInput(**base)


# ---------------- 1. 跨城时长 ----------------


def test_cross_city_uses_rail_not_transit() -> None:
    """桂林→南宁必须用铁路时长（130 分钟），不是公交估算的 1598 分钟。"""
    set_rail_minutes({("桂林市", "南宁市"): 130})
    req = _req()
    a = _poi(1, "桂林市", 25.30, 110.30)
    b = _poi(2, "南宁市", 22.82, 108.32)
    minutes, mode, estimated = travel_minutes(req, a, b)
    assert mode == "rail"
    assert minutes == 130
    assert estimated is False


def test_cross_city_without_rail_data_uses_penalty() -> None:
    """没有直达接驳数据时给惩罚值，不给出 26 小时这种失真数字。"""
    set_rail_minutes({})
    req = _req()
    a = _poi(1, "桂林市", 25.30, 110.30)
    b = _poi(2, "百色市", 23.90, 106.62)
    minutes, mode, _est = travel_minutes(req, a, b)
    assert mode == "rail"
    assert minutes == CROSS_CITY_NO_RAIL_MIN
    assert minutes < 400, "惩罚值不应大到让行程必然不可行"


def test_origin_to_first_stop_uses_origin_city() -> None:
    """起点→首站跨城也要用铁路（origin_city 参与判断）。"""
    set_rail_minutes({("桂林市", "南宁市"): 130})
    req = _req(origin_city="桂林市")
    b = _poi(2, "南宁市", 22.82, 108.32)
    minutes, mode, _est = travel_minutes(req, None, b)
    assert mode == "rail" and minutes == 130


def test_same_city_uses_haversine_estimate() -> None:
    """同城仍走距离估算（行为不变）。"""
    set_rail_minutes({})
    req = _req()
    a = _poi(1, "桂林市", 25.30, 110.30)
    b = _poi(2, "桂林市", 25.32, 110.32)
    _minutes, mode, estimated = travel_minutes(req, a, b)
    assert mode in ("walking", "transit")
    assert estimated is True


def test_rail_transfer_is_bidirectional() -> None:
    """A→B 与 B→A 等价。"""
    set_rail_minutes({("南宁市", "桂林市"): 130})
    assert rail_transfer_minutes("桂林市", "南宁市") == 130
    assert rail_transfer_minutes("南宁市", "桂林市") == 130
    assert rail_transfer_minutes("桂林市", "桂林市") is None


# ---------------- 2. 步行口径 ----------------


def test_walk_of_counts_in_site_walking() -> None:
    """站内步行按强度映射（10/25/45），餐饮固定 10。"""
    assert _walk_of(_poi(1, "桂林市", 25.3, 110.3, walk_intensity=1)) == 10
    assert _walk_of(_poi(1, "桂林市", 25.3, 110.3, walk_intensity=2)) == 25
    assert _walk_of(_poi(1, "桂林市", 25.3, 110.3, walk_intensity=3)) == 45
    assert _walk_of(_poi(1, "桂林市", 25.3, 110.3, category="food")) == 10


def test_walk_cb_includes_in_site_walking() -> None:
    """求解器的步行约束必须把站内步行算进去（否则约束形同虚设）。

    判据：把一天塞满 5 个 walk_intensity=3 的点，walk_cap=120 时排不出 5 个。
    """
    from app.solver.model import _route_one_day

    set_rail_minutes({})
    req = _req(days=1)
    subset = [_poi(i, "桂林市", 25.30 + i * 0.002, 110.30 + i * 0.002, walk_intensity=3)
              for i in range(1, 6)]
    ordered, _dropped, _timeout = _route_one_day(req, subset, 1, walk_cap=120)
    # 5 个点 × 45 分钟 = 225 > 120，不可能全排
    assert ordered is None or len(ordered) < 5


# ---------------- 3. 时间窗 ----------------


def test_build_plan_drops_stop_that_would_overrun_cutoff() -> None:
    """离开时刻超过停止入场的点必须被跳过（否则校验器判 WINDOW_VIOLATION）。

    2026-12-19 修正：原用例把"09:00 出发、11:00 开放"当成超 cutoff 场景，
    但那种情况正确行为是**等到 11:00 再进**（`arrive` 早于开放 ≠ 违规）。
    `_build_plan` 已改为"早到等待"，所以这里改用真正超限的场景：
    停留 60 分钟、11:00 开放、**11:30 停止入场** → 最早 11:00 进、12:00 出，
    离开 12:00 > cutoff 11:30，必须丢弃。
    """
    set_rail_minutes({})
    req = _req(days=1, start_time="09:00")
    p = _poi(1, "桂林市", 25.329, 110.302, open_min=660, close_min=840,
             entry_cutoff_min=690, stay_minutes=60)
    plan = _build_plan(req, [[p]], "2026-12-12")
    day = plan["days"][0]
    assert day["stops"] == [], "离开超 cutoff 的点不应出现在计划里"
    assert plan.get("_dropped") == [1], "被跳过的点要如实记录"


def test_build_plan_waits_when_arriving_before_opening() -> None:
    """到达早于开放时刻 → **等到开放**，不丢弃（2026-12-19 修复）。

    这是真实高频场景：08:30 出发、08:52 到景区、09:00 开门。
    原实现把"早到"判成时间窗违规直接丢站，导致整天站点全丢、行程 0 站。
    """
    set_rail_minutes({})
    req = _req(days=1, start_time="08:30")
    p = _poi(1, "桂林市", 25.329, 110.302, open_min=540, close_min=1080,
             entry_cutoff_min=990, stay_minutes=30)
    plan = _build_plan(req, [[p]], "2026-12-12")
    stops = plan["days"][0]["stops"]
    assert len(stops) == 1, "早到应等待，不是丢弃"
    assert stops[0]["arrive"] == "09:00", "应等到开放时刻"
    assert (stops[0]["travel"] or {}).get("wait_minutes", 0) > 0, "等待时长要如实记录"


def test_build_plan_keeps_stop_within_window() -> None:
    """时间窗内正常的点要保留。"""
    set_rail_minutes({})
    req = _req(days=1, start_time="09:00")
    p = _poi(1, "桂林市", 25.329, 110.302, open_min=540, close_min=1080,
             entry_cutoff_min=1020, stay_minutes=60)
    plan = _build_plan(req, [[p]], "2026-12-12")
    assert len(plan["days"][0]["stops"]) == 1
    assert plan.get("_dropped") == []


# ---------------- 4. 多城分天 ----------------


def test_split_days_allocates_across_cities() -> None:
    """两个城市时，两城都要分到天数（不能一城占满）。"""
    req = _req(days=3, origin_city="桂林市")
    guilin = [_poi(i, "桂林市", 25.30 + i * 0.01, 110.30) for i in range(1, 7)]
    nanning = [_poi(10 + i, "南宁市", 22.80 + i * 0.01, 108.30) for i in range(1, 7)]
    buckets = split_days(req, guilin + nanning)
    assert len(buckets) == 3
    cities_used = {p.city for b in buckets for p in b}
    assert cities_used == {"桂林市", "南宁市"}, f"两城都应出现，实际 {cities_used}"


def test_split_days_single_city_unchanged() -> None:
    """单城时行为不变（全部点都在桂林）。"""
    req = _req(days=2, origin_city="桂林市")
    guilin = [_poi(i, "桂林市", 25.30 + i * 0.01, 110.30) for i in range(1, 9)]
    buckets = split_days(req, guilin)
    assert len(buckets) == 2
    assert {p.city for b in buckets for p in b} == {"桂林市"}


def test_split_days_respects_poi_cap() -> None:
    """每天不超过 poi_cap（relaxed=5）。"""
    req = _req(days=2, rhythm="relaxed")
    pois = [_poi(i, "桂林市", 25.30 + i * 0.001, 110.30) for i in range(1, 21)]
    buckets = split_days(req, pois)
    assert all(len(b) <= 5 for b in buckets), [len(b) for b in buckets]


# ---------------- 接驳表 ----------------


def test_solve_loads_rail_minutes_from_request() -> None:
    """solve() 把 req.rail_minutes 载入进程内缓存（求解器在进程池里无 DB 访问）。"""
    from app.solver.model import solve

    set_rail_minutes({})
    req = _req(days=1, rail_minutes={"桂林市->南宁市": 130})
    solve(req, [_poi(1, "桂林市", 25.30, 110.30)])
    assert rail_transfer_minutes("桂林市", "南宁市") == 130


@pytest.mark.parametrize("bad", [None, {}, {"桂林市": 1}, {"桂林市->南宁市": "abc"}])
def test_solve_tolerates_bad_rail_minutes(bad) -> None:
    """异常/残缺的接驳表不应让求解崩溃。"""
    from app.solver.model import solve

    req = _req(days=1, rail_minutes=bad)
    outcome = solve(req, [_poi(1, "桂林市", 25.30, 110.30)])
    assert outcome is not None
