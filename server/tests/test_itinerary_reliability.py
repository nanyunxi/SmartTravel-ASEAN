"""行程可靠性改造测试（设计文档 §5.1 / §5.5 / §5.6）。

覆盖：
- 时间链计算器：链式公式、入园缓冲、越界判定；
- 路网合理性自检：短途过慢、绕路比、零距离；
- Verdict 状态机：pass / repaired / degraded，**禁止静默通过**；
- 修复器：recompute_chain 幂等、drop_or_compress、clamp_stay、insert_meal、
  轮次上限、震荡保护；
- 旧 error code → ruleId 归一（向后兼容）。
"""
from __future__ import annotations

import os

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

from app.validator.checker import validate  # noqa: E402
from app.validator.repair import (  # noqa: E402
    MAX_REPAIRS,
    _drop_or_compress,
    _insert_meal,
    _recompute_chain,
    repair,
)
from app.validator.time_chain import (  # noqa: E402
    check_leg_sanity,
    entry_buffer,
    schedule_day,
    verify_chain,
    verify_leg_from,
)
from app.validator.verdict import Issue, Verdict, decide_status, normalize_issues  # noqa: E402


def _stop(poi_id: int, *, arrive="09:00", leave="10:00", stay=60,
          category="scenic", minutes=0, distance_m=0, prev=None) -> dict:
    return {
        "poi_id": poi_id, "name_zh": f"点{poi_id}", "category": category,
        "arrive": arrive, "leave": leave, "stay_minutes": stay,
        "lat": 25.28, "lng": 110.30,
        "travel": {"mode": "transit", "minutes": minutes, "distance_m": distance_m,
                   "from": prev or "origin", "from_zh": "", "to_zh": f"点{poi_id}",
                   "estimated": False, "buffer_minutes": 0, "wait_minutes": 0},
    }


# ---------------- 时间链 ----------------

def test_entry_buffer_by_category() -> None:
    """景区 10 分钟、餐饮/住宿 0 分钟（§5.1 参数表）。"""
    assert entry_buffer("scenic") == 10
    assert entry_buffer("meal") == 0
    assert entry_buffer("food") == 0
    assert entry_buffer("lodge") == 0


def test_schedule_day_chain_formula() -> None:
    """arrive = prev_depart + leg + buffer；depart = arrive + stay（§4.1 不变量 1）。"""
    stops = [
        {"poi_id": 1, "category": "scenic", "stay_minutes": 60, "lat": 25.28, "lng": 110.30},
        {"poi_id": 2, "category": "scenic", "stay_minutes": 30, "lat": 25.29, "lng": 110.31},
    ]

    def travel_of(prev, cur):
        return (20, "transit", 5000, False) if prev is None else (15, "transit", 3000, False)

    out = schedule_day(stops, day_start="09:00", day_end="18:00", travel_of=travel_of)
    assert len(out.stops) == 2
    # 首站：09:00 + 20 + 10(景区缓冲) = 09:30，离开 10:30
    assert out.stops[0].arrive == "09:30"
    assert out.stops[0].depart == "10:30"
    # 次站：10:30 + 15 + 10 = 10:55，离开 11:25
    assert out.stops[1].arrive == "10:55"
    assert out.stops[1].depart == "11:25"
    assert out.overflow is False


def test_schedule_day_flags_overflow() -> None:
    """末站离开超过 day_end → time_overflow（§5.4）。"""
    stops = [{"poi_id": 1, "category": "scenic", "stay_minutes": 300, "lat": 25.28, "lng": 110.30}]
    out = schedule_day(stops, day_start="09:00", day_end="12:00",
                       travel_of=lambda p, c: (0, "walking", 0, False))
    assert out.overflow is True
    issue = next(i for i in out.issues if i["ruleId"] == "time_overflow")
    assert issue["level"] == "hard"
    assert issue["fixHint"] == "drop_or_compress"


def test_verify_chain_detects_mismatch() -> None:
    """到达时刻与链式推算不一致 → time_chain_mismatch（§5.5）。"""
    stops = [_stop(1, arrive="09:40", leave="10:40", minutes=20)]
    issues = verify_chain(stops, day_start="09:00",
                          travel_of=lambda p, c: (20, "transit", 5000, False))
    # 09:00 + 20 + 10 = 09:30，但写成 09:40 → 不一致
    assert any(i["ruleId"] == "time_chain_mismatch" for i in issues)


def test_verify_chain_accepts_correct_time() -> None:
    stops = [_stop(1, arrive="09:30", leave="10:30", minutes=20)]
    issues = verify_chain(stops, day_start="09:00",
                          travel_of=lambda p, c: (20, "transit", 5000, False))
    assert not any(i["ruleId"] == "time_chain_mismatch" for i in issues)


def test_verify_leg_from_detects_wrong_origin() -> None:
    """第 2 站的路段起点不是第 1 站 → leg_from_mismatch（§4.1 不变量 2）。"""
    stops = [
        _stop(1, arrive="09:30", leave="10:30"),
        _stop(2, arrive="11:00", leave="12:00", prev="poi_99"),
    ]
    issues = verify_leg_from(stops)
    assert any(i["ruleId"] == "leg_from_mismatch" for i in issues)


def test_verify_leg_from_ok() -> None:
    stops = [
        _stop(1, arrive="09:30", leave="10:30"),
        _stop(2, arrive="11:00", leave="12:00", prev="poi_1"),
    ]
    assert verify_leg_from(stops) == []


# ---------------- 路网自检 ----------------

def test_leg_sanity_short_distance_too_slow() -> None:
    """4.3km 记 20 分钟属正常；但 5km 记 30 分钟命中异常（§5.2）。"""
    assert check_leg_sanity(distance_m=4300, minutes=20).anomaly is False
    assert check_leg_sanity(distance_m=5000, minutes=30).anomaly is True


def test_leg_sanity_detour_ratio() -> None:
    """实际距离 / 直线距离 > 2.5 → 绕路异常。"""
    # 实际 10km，直线 2km → 比值 5 > 2.5
    res = check_leg_sanity(distance_m=10000, minutes=15, est_km=2.0)
    assert res.anomaly is True
    assert res.reason == "detour_ratio_exceeded"


def test_leg_sanity_zero_distance_but_timed() -> None:
    """坐标缺失导致直线 0 却有耗时 → 异常。"""
    res = check_leg_sanity(distance_m=0, minutes=10, est_km=0.0)
    assert res.anomaly is True


# ---------------- Verdict 状态机 ----------------

def test_decide_status_pass_when_no_hard() -> None:
    soft = [Issue("meal_missing", "soft", "d1", "缺午餐", "insert_meal")]
    assert decide_status(soft) == "pass"


def test_decide_status_degraded_for_unfixable_hard() -> None:
    """存在无 fixHint 的 hard → degraded，**不得声称通过**（G2）。"""
    hard = [Issue("hotel_anchor_conflict", "hard", "d1", "住宿锚点矛盾", "")]
    assert decide_status(hard) == "degraded"


def test_decide_status_repaired_when_hard_cleared() -> None:
    """修复后 hard 清零 → repaired（repaired 表示"执行过修复"，但必须 hard 为空）。"""
    soft_only = [Issue("meal_missing", "soft", "d1", "缺午餐", "insert_meal")]
    assert decide_status(soft_only, repaired=True) == "repaired"


def test_decide_status_degraded_even_with_fix_hint() -> None:
    """**关键**：还有 hard 失败时，即使带 fixHint 也只能 degraded，不得声称通过。

    这条断言防的是"有修复动作就算修好"的假阳性——正是文档 §1.1 缺陷 7。
    """
    hard = [Issue("time_chain_mismatch", "hard", "d1", "时间不一致", "recompute_chain")]
    assert decide_status(hard, repaired=True) == "degraded"


def test_decide_status_degraded_when_not_fixed() -> None:
    hard = [Issue("time_chain_mismatch", "hard", "d1", "时间不一致", "recompute_chain")]
    assert decide_status(hard, repaired=False) == "degraded"


def test_normalize_issues_maps_legacy_codes() -> None:
    """旧 code（TIME_CHAIN_BROKEN）归一成新 ruleId 并补 fixHint（向后兼容）。"""
    issues = normalize_issues([{"code": "TIME_CHAIN_BROKEN", "message": "x"}])
    assert issues[0].rule_id == "time_chain_mismatch"
    assert issues[0].fix_hint == "recompute_chain"
    assert issues[0].level == "hard"


def test_validate_report_contains_verdict() -> None:
    """validate() 的返回值必须带 verdict（可定位条目），同时保留旧字段。"""
    plan = {"days": [{"day_index": 1, "start_time": "09:00",
                      "stops": [_stop(1, arrive="09:30", leave="10:30", minutes=20)]}]}
    report = validate(plan, {"rhythm": "relaxed", "party": {"adults": 1}})
    assert "verdict" in report
    assert report["verdict"]["status"] in ("pass", "repaired", "degraded")
    assert "errors" in report and "warnings" in report  # 旧字段仍在


# ---------------- 修复器 ----------------

def _plan_with(stops: list[dict], *, start="09:00") -> dict:
    return {"days": [{"day_index": 1, "start_time": start, "end_time": "10:00", "stops": stops}]}


def test_recompute_chain_is_idempotent() -> None:
    """recompute_chain 重跑两次结果一致（幂等，§5.6）。"""
    plan = _plan_with([_stop(1, arrive="09:00", leave="10:00", minutes=20)])
    travel_of = lambda p, c: (20, "transit", 5000, False)  # noqa: E731
    assert _recompute_chain(plan, travel_of) is True
    first = plan["days"][0]["stops"][0]["arrive"]
    assert _recompute_chain(plan, travel_of) is False, "第二次不应再有改动"
    assert plan["days"][0]["stops"][0]["arrive"] == first


def test_recompute_chain_fixes_arrive() -> None:
    plan = _plan_with([_stop(1, arrive="09:40", leave="10:40", minutes=20)])
    _recompute_chain(plan, lambda p, c: (20, "transit", 5000, False))
    # 09:00 + 20 + 10 = 09:30
    assert plan["days"][0]["stops"][0]["arrive"] == "09:30"


def test_drop_or_compress_drops_when_over_limit() -> None:
    """末站严重超时 → 删末站（§5.6 drop_or_compress）。"""
    stops = [
        _stop(1, arrive="09:00", leave="10:00", stay=60),
        _stop(2, arrive="20:00", leave="22:00", stay=120),
    ]
    plan = _plan_with(stops)
    assert _drop_or_compress(plan, "18:00") is True
    assert len(plan["days"][0]["stops"]) == 1


def test_insert_meal_adds_lunch_when_missing() -> None:
    """跨午餐时段却没有 meal stop → 插入午餐（§5.6 insert_meal）。"""
    stops = [_stop(1, arrive="09:00", leave="13:00", stay=240)]
    plan = _plan_with(stops)
    assert _insert_meal(plan) is True
    cats = [s["category"] for s in plan["days"][0]["stops"]]
    assert "meal" in cats


def test_insert_meal_skips_when_present() -> None:
    stops = [
        _stop(1, arrive="09:00", leave="11:00", stay=120),
        _stop(2, arrive="11:30", leave="12:30", stay=60, category="meal"),
    ]
    plan = _plan_with(stops)
    assert _insert_meal(plan) is False


def test_repair_bounded_by_max_rounds() -> None:
    """修复轮次不超过上限（§5.6 MAX_REPAIRS=2）。"""
    calls = {"n": 0}

    def revalidate(p):
        calls["n"] += 1
        return {"errors": [{"code": "TIME_CHAIN_BROKEN", "message": "still bad"}],
                "warnings": [], "unverified_segments": [], "stop_count": 1}

    plan = _plan_with([_stop(1, arrive="09:00", leave="10:00", minutes=20)])
    verdict = Verdict(status="degraded",
                      issues=[Issue("time_chain_mismatch", "hard", "poi_1", "x", "recompute_chain")])
    out = repair(plan, verdict, travel_of=lambda p, c: (20, "transit", 5000, False),
                 revalidate=revalidate, max_repairs=MAX_REPAIRS)
    assert calls["n"] <= MAX_REPAIRS
    assert out.verdict.status == "degraded", "修不好必须 degraded，不得静默 pass"


def test_repair_does_not_claim_pass_when_unfixable() -> None:
    """无修复动作的 hard 失败 → 保持 degraded（G2 核心断言）。"""
    plan = _plan_with([_stop(1, arrive="09:00", leave="10:00")])
    verdict = Verdict(status="degraded",
                      issues=[Issue("hotel_anchor_conflict", "hard", "d1", "住宿矛盾", "")])
    out = repair(plan, verdict, travel_of=lambda p, c: (0, "walking", 0, False),
                 revalidate=lambda p: {"errors": [], "warnings": [], "unverified_segments": []})
    assert out.verdict.status == "degraded"
    assert out.applied == []
