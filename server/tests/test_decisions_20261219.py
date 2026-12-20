"""2026-12-19 决策落地测试。

四项：
1. `cross_city_day_trip` 不做自动修复，改走 conflict_options 的 A/B 两案；
2. `hotel_anchor_conflict` 降为 soft（不阻塞）；
3. `travel_estimated_long` 保持 soft 且**无修复动作**（不是缺口）；
4. 天气走方案 B：按天气现象分级（`severity_of`），不用降水概率。
"""
from __future__ import annotations

import os

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

from app.integrations.weather import severity_of  # noqa: E402
from app.schemas.slots import OriginIn, SlotsIn  # noqa: E402
from app.services.itinerary import cross_city_options  # noqa: E402
from app.validator.checker import validate  # noqa: E402
from app.validator.verdict import (  # noqa: E402
    LEGACY_CODE_TO_RULE,
    RULE_FIX_HINTS,
    RULE_LEVELS,
    Issue,
    decide_status,
    normalize_issues,
)

# ---------------- ① 跨城：不自动修复 ----------------

def test_cross_city_has_no_auto_fix_hint() -> None:
    """**核心决策**：跨城不给自动修复（自动改住宿/删景点都是替用户做主）。"""
    assert "cross_city_day_trip" not in RULE_FIX_HINTS
    assert RULE_LEVELS["cross_city_day_trip"] == "hard"


def test_cross_city_without_fix_goes_degraded() -> None:
    """无 fixHint 的 hard → degraded（交给 conflict_options，不静默通过）。"""
    issues = [Issue("cross_city_day_trip", "hard", "d1_s1", "跨城未过夜", "")]
    assert decide_status(issues) == "degraded"


def _plan_with_city(cities: list[str]) -> dict:
    stops = []
    for i, city in enumerate(cities, start=1):
        stops.append({
            "seq": i, "poi_id": i, "name_zh": f"{city}点{i}", "city": city,
            "category": "scenic", "arrive": "09:00", "leave": "10:00",
            "stay_minutes": 60, "walk_minutes": 0, "locked": False,
            "travel": {"mode": "transit", "minutes": 20, "distance_m": 10000,
                       "from": "origin", "from_zh": "", "to_zh": "", "estimated": False,
                       "buffer_minutes": 0, "wait_minutes": 0},
            "ticket_cny": 0.0, "ticket_known": True, "citations": [], "warnings": [],
        })
    return {"days": [{"day_index": 1, "start_time": "09:00", "end_time": "18:00",
                      "stops": stops}]}


def _slots(origin_name="桂林市") -> SlotsIn:
    return SlotsIn(
        days=2, locale="zh-CN",
        origin=OriginIn(name=origin_name, name_zh=origin_name, lat=25.27, lng=110.29),
    )


def test_cross_city_options_generated_for_far_stop() -> None:
    """跨城站点存在 → 产出 A（住目的地）/ B（删远端点）两案。"""
    plan = _plan_with_city(["桂林市", "柳州市"])
    options = cross_city_options(plan, _slots())
    assert len(options) == 2
    keys = {o["key"] for o in options}
    assert keys == {"more", "less"}
    # A 案保留全部站点，B 案删掉柳州
    a = next(o for o in options if o["key"] == "more")
    b = next(o for o in options if o["key"] == "less")
    assert len(a["plan"]["days"][0]["stops"]) == 2
    assert len(b["plan"]["days"][0]["stops"]) == 1
    assert b["stats"]["dropped"]


def test_cross_city_options_empty_when_same_city() -> None:
    """全在出发城市 → 不产跨城选项（不误报）。"""
    plan = _plan_with_city(["桂林市", "桂林市"])
    assert cross_city_options(plan, _slots()) == []


def test_cross_city_options_do_not_mutate_original() -> None:
    """两案是深拷贝，不能污染原 plan（否则用户点 A 会改到 B）。"""
    plan = _plan_with_city(["桂林市", "柳州市"])
    before = len(plan["days"][0]["stops"])
    cross_city_options(plan, _slots())
    assert len(plan["days"][0]["stops"]) == before


# ---------------- ② 住宿锚点降 soft ----------------

def test_hotel_anchor_is_soft_now() -> None:
    """降为 soft：不阻塞、不 degraded（当前只有区域偏好，没有每日住宿点）。"""
    assert RULE_LEVELS["hotel_anchor_conflict"] == "soft"
    issues = [Issue("hotel_anchor_conflict", "soft", "d1", "住宿区域与动线不符", "")]
    assert decide_status(issues) == "pass"


# ---------------- ③ travel_estimated_long 不是缺口 ----------------

def test_travel_estimated_long_is_soft_without_fix() -> None:
    """保持 soft 且无修复动作——这是设计如此，不是缺口。"""
    assert RULE_LEVELS["travel_estimated_long"] == "soft"
    assert "travel_estimated_long" not in RULE_FIX_HINTS
    issues = [Issue("travel_estimated_long", "soft", "d1", "估算路段较长", "")]
    assert decide_status(issues) == "pass"


# ---------------- ④ 天气方案 B：现象分级 ----------------

def test_severity_no_rain() -> None:
    for cond in ("晴", "多云", "阴", "雾", "霾", ""):
        assert severity_of(cond) == 0, cond


def test_severity_light_rain() -> None:
    assert severity_of("小雨") == 1
    assert severity_of("阵雨") == 1


def test_severity_moderate_rain() -> None:
    assert severity_of("中雨") == 2


def test_severity_heavy_rain() -> None:
    assert severity_of("大雨") == 3


def test_severity_extreme() -> None:
    for cond in ("暴雨", "大暴雨", "特大暴雨", "台风", "冰雹", "雷阵雨"):
        assert severity_of(cond) == 4, cond


def test_severity_unknown_condition_is_zero() -> None:
    """未知现象返回 0（不误伤）——宁可少拦一次也不误判正常行程。"""
    assert severity_of("某种没见过的天气") == 0


def _weather_plan(indoor_kind: str) -> dict:
    return {"days": [{
        "day_index": 1, "start_time": "09:00", "end_time": "18:00",
        "stops": [{
            "seq": 1, "poi_id": 1, "name_zh": "户外点", "city": "桂林市",
            "category": "scenic", "arrive": "09:00", "leave": "10:00",
            "stay_minutes": 60, "walk_minutes": 0, "locked": False, "indoor": indoor_kind,
            "travel": {"mode": "walking", "minutes": 0, "distance_m": 0, "from": "origin",
                       "from_zh": "", "to_zh": "", "estimated": False,
                       "buffer_minutes": 0, "wait_minutes": 0},
            "ticket_cny": 0.0, "ticket_known": True, "citations": [], "warnings": [],
        }],
    }]}


def test_heavy_rain_flags_outdoor_stop() -> None:
    """暴雨(4) + 户外站点 → WEATHER_OUTDOOR_CONFLICT（hard）。"""
    report = validate(_weather_plan("outdoor"), {"rhythm": "relaxed", "party": {"adults": 1}},
                      weather={1: 4})
    codes = [e["code"] for e in report["errors"]]
    assert "WEATHER_OUTDOOR_CONFLICT" in codes


def test_moderate_rain_only_warns() -> None:
    """中雨(2) 只给 soft 提示，不阻塞。"""
    report = validate(_weather_plan("outdoor"), {"rhythm": "relaxed", "party": {"adults": 1}},
                      weather={1: 2})
    codes = [e["code"] for e in report["errors"]]
    assert "WEATHER_OUTDOOR_CONFLICT" not in codes
    warns = [w["code"] for w in report["warnings"]]
    assert "WEATHER_OUTDOOR_SOFT" in warns


def test_indoor_stop_not_flagged_in_rain() -> None:
    """室内/混合站点雨天不冲突。"""
    for kind in ("indoor", "mixed"):
        report = validate(_weather_plan(kind), {"rhythm": "relaxed", "party": {"adults": 1}},
                          weather={1: 4})
        codes = [e["code"] for e in report["errors"]]
        assert "WEATHER_OUTDOOR_CONFLICT" not in codes, kind


def test_unknown_indoor_not_flagged() -> None:
    """**关键**：indoor=unknown 不误伤（数据缺失按软约束，§5.7）。"""
    report = validate(_weather_plan("unknown"), {"rhythm": "relaxed", "party": {"adults": 1}},
                      weather={1: 4})
    codes = [e["code"] for e in report["errors"]]
    assert "WEATHER_OUTDOOR_CONFLICT" not in codes


def test_weather_code_maps_to_rule() -> None:
    assert LEGACY_CODE_TO_RULE["WEATHER_OUTDOOR_CONFLICT"] == "weather_outdoor_conflict"
    assert RULE_FIX_HINTS["weather_outdoor_conflict"] == "swap_indoor"


# ---------------- ⑤ 映射语义等价性（2026-12-19 修正的 bug） ----------------

def test_budget_exceeded_not_mapped_to_time_overflow() -> None:
    """**关键 bug 回归**：预算超支不得映射成 time_overflow。

    早期映射会让修复器用 `drop_or_compress`（删站点）去修"钱不够"——
    删掉景点并不能让预算变够，只会让用户少玩。实测 27 条 failed 里
    13 条 BUDGET_EXCEEDED 全被误标。
    """
    assert "BUDGET_EXCEEDED" not in LEGACY_CODE_TO_RULE
    issues = normalize_issues([{"code": "BUDGET_EXCEEDED", "message": "超预算"}])
    assert issues[0].rule_id == "BUDGET_EXCEEDED", "应保留原 code，不挂假 ruleId"
    assert issues[0].fix_hint == "", "不得给出修复动作"


def test_walk_cap_not_mapped_to_max_drive() -> None:
    """步行超限 ≠ 乘车超限，**不得**映射成 max_drive_per_day。

    2026-12-19 更新：原先断言"完全不在映射表里"，但那样这条规则对前端不可见
    （人工审核行程里 2 处「步行量过大」因此抓不到）。现在映射到**独立的**
    `walk_cap_exceeded`，仍然满足本条的核心约束——不会被修复器当成乘车问题
    去删站点。这里改为断言"不映射到 max_drive_per_day"这个真正要防的东西。
    """
    assert LEGACY_CODE_TO_RULE.get("WALK_CAP_EXCEEDED") != "max_drive_per_day"
    issues = normalize_issues([{"code": "WALK_CAP_EXCEEDED", "message": "走太多"}])
    assert issues[0].rule_id == "walk_cap_exceeded"
    # 走不动是真的不可执行 → hard；但**没有自动修复动作**（不删站点糊弄过去）
    assert issues[0].level == "hard"
    assert issues[0].fix_hint == ""


def test_unmapped_codes_default_to_hard_and_degraded() -> None:
    """未映射的 code 保持 hard、无修复动作 → degraded（不静默通过）。"""
    for code in ("BUDGET_EXCEEDED", "CITATION_BROKEN",
                 "LOCK_MISSING", "EMPTY_DAY", "EMPTY_PLAN"):
        issues = normalize_issues([{"code": code, "message": "x"}])
        assert issues[0].level == "hard", code
        assert decide_status(issues) == "degraded", code


def test_mapped_codes_still_work() -> None:
    """有语义等价的映射保持有效。"""
    assert LEGACY_CODE_TO_RULE["TIME_CHAIN_BROKEN"] == "time_chain_mismatch"
    assert LEGACY_CODE_TO_RULE["WINDOW_VIOLATION"] == "open_hours_conflict"
    assert LEGACY_CODE_TO_RULE["MAX_DRIVE_EXCEEDED"] == "max_drive_per_day"
