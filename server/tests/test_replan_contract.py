"""C2 天级锁定契约单测（不依赖 PG，直接测领域层 + 错误目录）。"""
from __future__ import annotations

import pytest

from app.core.errors import ERROR_CATALOG
from app.solver.replan import apply_lock_change, check_locked_day, replan_diff


def _plan(locked: bool = False) -> dict:
    return {
        "days": [
            {
                "day_index": 1,
                "locked_day": locked,
                "stops": [
                    {"poi_id": 1, "arrive": "09:00", "leave": "10:00", "seq": 1},
                    {"poi_id": 2, "arrive": "10:30", "leave": "11:30", "seq": 2},
                ],
            },
            {"day_index": 2, "locked_day": False, "stops": []},
        ]
    }


def test_locked_day_blocks_structural_changes() -> None:
    plan = _plan(locked=True)
    for change_type in ("add_poi", "remove_poi", "swap_poi"):
        with pytest.raises(ValueError) as exc:
            check_locked_day(plan, change_type, 1)
        assert str(exc.value) == "LOCKED_DAY_CONFLICT"


def test_locked_day_allows_state_changes() -> None:
    plan = _plan(locked=True)
    for change_type in ("lock_day", "unlock_day", "lock", "unlock"):
        check_locked_day(plan, change_type, 1)  # 不抛异常


def test_unlock_day_allows_structural_changes() -> None:
    plan = _plan(locked=True)
    apply_lock_change(plan, {"type": "unlock_day", "day_index": 1})
    assert plan["days"][0]["locked_day"] is False
    check_locked_day(plan, "add_poi", 1)


def test_invalid_day_rejected() -> None:
    with pytest.raises(ValueError) as exc:
        check_locked_day(_plan(), "add_poi", 9)
    assert str(exc.value) == "INVALID_DAY"


def test_error_code_catalog_contains_c2_codes() -> None:
    for code in ("LOCKED_DAY_CONFLICT", "INVALID_DAY", "STOP_NOT_FOUND", "NO_FIT", "POI_EXISTS"):
        assert code in ERROR_CATALOG


def test_replan_diff_zero_when_unchanged() -> None:
    plan = _plan()
    diff = replan_diff(plan, plan)
    assert diff["changed_stops"] == 0
    assert diff["changed_ratio"] == 0.0
    assert diff["unaffected_field_stability"] == 1.0


def test_replan_diff_detects_time_change() -> None:
    before = _plan()
    after = _plan()
    after["days"][0]["stops"][0]["arrive"] = "09:30"
    diff = replan_diff(before, after)
    assert diff["changed_stops"] == 1
    assert diff["unchanged_stops"] == 1
