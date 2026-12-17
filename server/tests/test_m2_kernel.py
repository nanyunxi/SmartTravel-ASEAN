"""阶段1（M2 计算内核）纯逻辑测试：台账口径、求解器、校验器、翻译数字守卫、契约。

不依赖 PG/Redis：直接构造领域对象。
"""
from __future__ import annotations

import os
from datetime import date

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import pytest

from app.facts.ledger import poi_window, ticket_for
from app.facts.translate import _normalize_numbers, _numbers_match
from app.models import FactRecord
from app.schemas.slots import SlotsIn
from app.solver.model import PoiInput, SolveRequest, solve
from app.solver.params import to_min
from app.solver.replan import check_locked_day, replan_diff
from app.validator.checker import validate


def _hours(fid, open_h, close_h, grade="reference"):
    return FactRecord(
        id=fid, fact_key=f"k{fid}", category="hours", poi_id=100, question="q", answer_text="a",
        source_id=1, source_quote="quote", fetched_at=date(2026, 11, 17), status="active",
        constraint_grade=grade, verified_level="A", translations={},
        answer_value={"open": open_h, "close": close_h},
    )


def _ticket(fid, inc, adult=None, conc=None, grade="hard"):
    av: dict = {"includes": inc}
    if adult is not None:
        av["adult"] = adult
    if conc is not None:
        av["concession"] = conc
    return FactRecord(
        id=fid, fact_key=f"t{fid}", category="ticket", poi_id=100, question="q", answer_text="a",
        source_id=1, source_quote="quote", fetched_at=date(2026, 11, 17), status="active",
        constraint_grade=grade, verified_level="A", translations={}, answer_value=av,
    )


# ---------------- 台账：保守交集 ----------------

def test_multi_source_conservative_intersection() -> None:
    """遇龙河三口径：保守交集 08:00–17:30，reference 级再收窄 ±30（§6.4 / 评审 v3 N2）。"""
    facts = [_hours(1, "08:00", "17:30"), _hours(2, "08:00", "18:00"), _hours(3, "07:00", "17:30")]
    w = poi_window(facts, "scenic", [], 100)
    assert w.open == to_min("08:30")
    assert w.close == to_min("17:00")
    assert w.entry_cutoff == to_min("17:00")
    assert w.multi is True
    assert w.fact_ids == [1, 2, 3]


def test_all_day_hard_for_free_street() -> None:
    facts = [_hours(1, "00:00", "24:00", grade="hard")]
    w = poi_window(facts, "market", [], 1)
    assert (w.open, w.close, w.entry_cutoff) == (0, 1440, 1440)
    assert w.grade == "hard"


def test_blocked_facts_exclude_poi() -> None:
    facts = [_hours(1, "08:00", "18:00", grade="blocked")]
    assert poi_window(facts, "scenic", [], 7) is None


def test_ticket_grouping_picks_lowest_valid_group() -> None:
    facts = [
        _ticket(1, ["门票", "索道"], 260),
        _ticket(2, ["门票", "索道"], 130),
        _ticket(3, ["门票", "往返索道"], 208, grade="reference"),
    ]
    t = ticket_for(facts, {"adults": 1, "elders": 0, "children": 0})
    assert t.total == 208
    assert t.known is True
    assert t.fact_ids == [3]


def test_ticket_concession_for_elders() -> None:
    facts = [_ticket(1, ["门票"], 260, conc=130)]
    t = ticket_for(facts, {"adults": 2, "elders": 1, "children": 0})
    assert t.total == 260 * 2 + 130


def test_ticket_unknown_when_no_includes() -> None:
    facts = [_ticket(1, None, 50)]
    t = ticket_for(facts, {"adults": 1, "elders": 0, "children": 0})
    assert t.known is False


# ---------------- 求解器 ----------------

def _poi(pid, name, lat, lng, **kw) -> PoiInput:
    base = dict(id=pid, name_zh=name, lat=lat, lng=lng, stay_minutes=60, walk_intensity=2,
                category="scenic", open_min=to_min("08:00"), close_min=to_min("18:00"),
                entry_cutoff_min=to_min("17:30"), ticket_cny=0, ticket_known=True)
    base.update(kw)
    return PoiInput(**base)


def test_solve_produces_feasible_plan() -> None:
    req = SolveRequest(days=1, start_date="2026-12-06", start_time="09:00", rhythm="relaxed",
                       origin_name="阳朔县城", origin_lat=24.776, origin_lng=110.494)
    out = solve(req, [_poi(1, "西街", 24.7785, 110.4965), _poi(2, "兴坪古镇", 24.9265, 110.5305)])
    assert out.feasible is True
    day = out.plan["days"][0]
    assert day["day_index"] == 1
    assert day["date"] == "2026-12-06"
    # 用餐占位是时间预留，不是景点：景点计数要排除 category=meal
    spots = [s for s in day["stops"] if s.get("category") != "meal"]
    assert len(spots) == 2
    # 09:00 出发、西街 60 分钟 + 兴坪 60 分钟会跨过午饭点 → 计划里必须留出用餐时间
    meals = [s for s in day["stops"] if s.get("category") == "meal"]
    assert meals and meals[0]["meal_key"] == "lunch"
    assert to_min("11:30") <= to_min(meals[0]["arrive"]) < to_min("13:30")
    assert spots[0]["travel"]["estimated"] is True  # 无矩阵时估算
    assert spots[0]["travel"]["buffer_minutes"] > 0, "段间必须留交通缓冲"
    assert day["walk_minutes"] >= 0


def test_solve_respects_locked_pois() -> None:
    req = SolveRequest(days=1, start_date="2026-12-06", start_time="09:00", rhythm="relaxed",
                       locked_ids=[2], origin_name="阳朔", origin_lat=24.776, origin_lng=110.494)
    pois = [_poi(1, "西街", 24.7785, 110.4965), _poi(2, "兴坪古镇", 24.9265, 110.5305)]
    out = solve(req, pois)
    assert out.feasible is True
    assert any(s["poi_id"] == 2 for s in out.plan["days"][0]["stops"])


def test_solve_budget_relaxation() -> None:
    req = SolveRequest(days=1, start_date="2026-12-06", start_time="09:00", rhythm="relaxed",
                       budget_cny=0, origin_name="阳朔", origin_lat=24.776, origin_lng=110.494)
    pois = [_poi(1, "西街", 24.7785, 110.4965, ticket_cny=100, ticket_known=True)]
    assert solve(req, pois).feasible is False
    req.relax_budget = True
    assert solve(req, pois).feasible is True


# ---------------- 校验器 ----------------

def _plan_one_day(stops: list[dict]) -> dict:
    return {"days": [{"day_index": 1, "date": "2026-12-06", "start_time": "09:00", "end_time": "12:00",
                      "walk_minutes": 0, "cost_cny": 0, "stops": stops}]}


def _stop(pid, arrive, leave, minutes=10, walk=0, ticket=0, citations=None) -> dict:
    return {
        "seq": 1, "poi_id": pid, "arrive": arrive, "leave": leave, "stay_minutes": 60,
        "walk_minutes": walk, "travel": {"mode": "walking", "minutes": minutes, "from": "origin",
                                         "from_zh": "阳朔", "to_zh": f"poi{pid}", "estimated": False},
        "ticket_cny": ticket, "citations": citations or [],
    }


def test_validator_passes_valid_plan() -> None:
    plan = _plan_one_day([
        _stop(1, "09:00", "10:00", minutes=0, walk=20),
        _stop(2, "10:00", "11:00", minutes=0, walk=20),
    ])
    report = validate(plan, {"rhythm": "relaxed", "party": {"adults": 1, "elders": 0, "children": 0}},
                      windows={1: {"open": 480, "entry_cutoff": 1020, "grade": "hard", "multi": False, "fact_ids": []},
                               2: {"open": 480, "entry_cutoff": 1020, "grade": "hard", "multi": False, "fact_ids": []}})
    assert report["passed"] is True
    assert report["errors"] == []


def test_validator_catches_time_chain_break() -> None:
    plan = _plan_one_day([
        _stop(1, "09:00", "10:00", minutes=0),
        _stop(2, "10:45", "11:45", minutes=30),  # 应为 10:30
    ])
    report = validate(plan, {"rhythm": "relaxed", "party": {"adults": 1}})
    assert any(e["code"] == "TIME_CHAIN_BROKEN" for e in report["errors"])


def test_validator_catches_window_violation() -> None:
    plan = _plan_one_day([_stop(1, "07:00", "08:00", minutes=0)])
    report = validate(plan, {"rhythm": "relaxed", "party": {"adults": 1}},
                      windows={1: {"open": 480, "entry_cutoff": 1020, "grade": "hard", "multi": False, "fact_ids": []}})
    assert any(e["code"] == "WINDOW_VIOLATION" for e in report["errors"])


def test_validator_catches_walk_cap() -> None:
    plan = _plan_one_day([_stop(1, "09:00", "10:00", minutes=0, walk=200)])
    report = validate(plan, {"rhythm": "relaxed", "party": {"adults": 1}})
    assert any(e["code"] == "WALK_CAP_EXCEEDED" for e in report["errors"])


def test_validator_catches_budget() -> None:
    plan = _plan_one_day([_stop(1, "09:00", "10:00", minutes=0, ticket=999)])
    day = plan["days"][0]
    day["cost_cny"] = 999
    report = validate(plan, {"rhythm": "relaxed", "party": {"adults": 1}, "budget_cny": 100})
    assert any(e["code"] == "BUDGET_EXCEEDED" for e in report["errors"])


def test_validator_estimated_leg_is_unverified() -> None:
    stop = _stop(1, "09:00", "10:00", minutes=30)
    stop["travel"]["estimated"] = True
    plan = _plan_one_day([stop])
    report = validate(plan, {"rhythm": "relaxed", "party": {"adults": 1}})
    assert report["passed"] is False
    assert report["unverified_segments"]


def test_validator_expired_fact_is_warning_not_error() -> None:
    """冒烟 5：过期事实只进 warnings，passed 不得因它变 false。"""
    citation = {"fact_id": 5, "original_text": "原文"}
    plan = _plan_one_day([_stop(1, "09:00", "10:00", minutes=0, citations=[citation])])
    report = validate(plan, {"rhythm": "relaxed", "party": {"adults": 1}},
                      fact_index={5: {"status": "expired", "expired": True, "valid_until": "2020-01-01"}},
                      windows={1: {"open": 480, "entry_cutoff": 1020, "grade": "hard", "multi": False, "fact_ids": []}})
    assert any(w["code"] == "FACT_EXPIRED" for w in report["warnings"])
    assert report["errors"] == []
    assert report["passed"] is True


def test_validator_missing_citation_is_error() -> None:
    plan = _plan_one_day([_stop(1, "09:00", "10:00", minutes=0, citations=[{"fact_id": 99}])])
    report = validate(plan, {"rhythm": "relaxed", "party": {"adults": 1}}, fact_index={})
    assert any(e["code"] == "CITATION_BROKEN" for e in report["errors"])


# ---------------- 翻译数字守卫 ----------------

def test_number_guard_detects_mismatch() -> None:
    assert _numbers_match("成人票260元/人", "Adult ticket 260 CNY per person") is True
    assert _numbers_match("成人票260元/人", "Adult ticket 208 CNY per person") is False
    assert _numbers_match("08:30-17:00", "08:30-17:00") is True
    assert _numbers_match("08:30-17:00", "09:30-17:00") is False


def test_number_guard_normalizes_decimals() -> None:
    assert _normalize_numbers("15.0 元") == ["15"]


# ---------------- 契约 ----------------

def test_slots_origin_required_for_solve() -> None:
    slots = SlotsIn(days=2, origin=None, locale="vi-VN")
    assert slots.origin is None


def test_replan_diff_detects_change() -> None:
    plan = {"days": [{"day_index": 1, "stops": [{"poi_id": 1, "arrive": "09:00", "leave": "10:00", "seq": 1}]}]}
    after = {"days": [{"day_index": 1, "stops": [{"poi_id": 1, "arrive": "09:30", "leave": "10:00", "seq": 1}]}]}
    diff = replan_diff(plan, after)
    assert diff["changed_stops"] == 1
    assert diff["changed_ratio"] == 1.0


def test_replan_locked_day_contract() -> None:
    plan = {"days": [{"day_index": 1, "locked_day": True, "stops": []}]}
    with pytest.raises(ValueError, match="LOCKED_DAY_CONFLICT"):
        check_locked_day(plan, "add_poi", 1)
