"""swap_indoor / reschedule_or_replace 测试（设计文档 §5.6 / §5.7）。

数据前提（2026-12-18 实测）：
- `indoor` 已填 97%（indoor 58 / mixed 62 / outdoor 572 / unknown 22）；
- `closed_days` 已填 97%（none 247 / unknown 216 / mon 13 / sun 3 / sat,sun 2 / lunar:1）。

数据纪律（§5.7）：`indoor=unknown` 与 `lunar:` 农历规则**不参与自动替换/挪天**，
缺失按软约束处理，不误伤用户行程。
"""
from __future__ import annotations

import os

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

from app.validator.repair import (  # noqa: E402
    EXECUTABLE_HINTS,
    INDOOR_REPLACEABLE,
    _closed_weekday,
    _reschedule_or_replace,
    _swap_indoor,
)
from app.validator.verdict import RULE_FIX_HINTS  # noqa: E402


def _stop(pid: int, *, indoor=None, category="scenic", fallback=None) -> dict:
    s = {
        "poi_id": pid, "name_zh": f"点{pid}", "category": category,
        "arrive": "09:00", "leave": "10:00", "stay_minutes": 60,
        "walk_minutes": 0, "locked": False,
        "travel": {"mode": "transit", "minutes": 20, "distance_m": 5000,
                   "from": "origin", "from_zh": "", "to_zh": f"点{pid}",
                   "estimated": False, "buffer_minutes": 0, "wait_minutes": 0},
        "ticket_cny": 0.0, "ticket_known": True, "citations": [], "warnings": [],
    }
    if indoor is not None:
        s["indoor"] = indoor
    if fallback is not None:
        s["indoor_fallback_poi_id"] = fallback
    return s


def _plan(days: list[list[dict]]) -> dict:
    return {"days": [
        {"day_index": i + 1, "start_time": "09:00", "end_time": "18:00", "stops": stops}
        for i, stops in enumerate(days)
    ]}


# ---------------- 规则接线 ----------------

def test_both_hints_registered_and_executable() -> None:
    assert RULE_FIX_HINTS["weather_outdoor_conflict"] == "swap_indoor"
    assert RULE_FIX_HINTS["open_hours_conflict"] == "reschedule_or_replace"
    assert "swap_indoor" in EXECUTABLE_HINTS
    assert "reschedule_or_replace" in EXECUTABLE_HINTS


# ---------------- swap_indoor ----------------

def test_swap_indoor_replaces_outdoor_with_fallback() -> None:
    """户外站点有室内备选 → 替换，并记下原 poi。"""
    plan = _plan([[_stop(1, indoor="outdoor", fallback=99)]])
    assert _swap_indoor(plan) is True
    stop = plan["days"][0]["stops"][0]
    assert stop["poi_id"] == 99
    assert stop["swapped_from_poi_id"] == 1
    assert stop["indoor"] == "indoor"


def test_swap_indoor_skips_indoor_and_mixed() -> None:
    """已经室内/混合的不动。"""
    plan = _plan([[_stop(1, indoor="indoor", fallback=99),
                   _stop(2, indoor="mixed", fallback=99)]])
    assert _swap_indoor(plan) is False
    assert [s["poi_id"] for s in plan["days"][0]["stops"]] == [1, 2]


def test_swap_indoor_does_not_touch_unknown() -> None:
    """**关键**：indoor=unknown 不误伤（数据缺失按软约束，§5.7）。"""
    plan = _plan([[_stop(1, indoor="unknown", fallback=99)]])
    assert _swap_indoor(plan) is False
    assert plan["days"][0]["stops"][0]["poi_id"] == 1


def test_swap_indoor_uses_injected_lookup() -> None:
    """站点本身没写 indoor 时，可通过回调查库。"""
    plan = _plan([[_stop(1, fallback=99)]])
    assert _swap_indoor(plan, indoor_of=lambda pid: "outdoor") is True
    assert plan["days"][0]["stops"][0]["poi_id"] == 99


def test_swap_indoor_no_fallback_leaves_stop() -> None:
    """户外但没备选 → 保持原样（不删、不猜）。"""
    plan = _plan([[_stop(1, indoor="outdoor")]])
    assert _swap_indoor(plan) is False
    assert plan["days"][0]["stops"][0]["poi_id"] == 1


def test_swap_indoor_skips_meal() -> None:
    plan = _plan([[_stop(1, indoor="outdoor", fallback=99, category="meal")]])
    assert _swap_indoor(plan) is False


def test_indoor_replaceable_set() -> None:
    assert INDOOR_REPLACEABLE == frozenset({"mixed", "indoor"})


# ---------------- reschedule_or_replace ----------------

def test_closed_weekday_none_never_closed() -> None:
    assert _closed_weekday("none", 1, "2026-12-21") is False


def test_closed_weekday_unknown_not_guessed() -> None:
    """unknown 不猜（不误伤）。"""
    assert _closed_weekday("unknown", 1, "2026-12-21") is False


def test_closed_weekday_matches_monday() -> None:
    """2026-12-21 是周一；closed_days='mon' → 第 1 天闭馆。"""
    assert _closed_weekday("mon", 1, "2026-12-21") is True
    assert _closed_weekday("mon", 2, "2026-12-21") is False  # 周二不闭


def test_closed_weekday_multi_token() -> None:
    """sat,sun 周末闭馆。2026-12-26 是周六，+1 是周日，两天都闭。"""
    assert _closed_weekday("sat,sun", 1, "2026-12-26") is True   # 周六
    assert _closed_weekday("sat,sun", 2, "2026-12-26") is True   # 周日
    assert _closed_weekday("sat,sun", 3, "2026-12-26") is False  # 周一开馆


def test_closed_weekday_lunar_not_guessed() -> None:
    """农历规则需外部日历，不猜。"""
    assert _closed_weekday("lunar:除夕当日", 1, "2026-12-21") is False


def test_closed_weekday_daily() -> None:
    assert _closed_weekday("daily", 1, "2026-12-21") is True


def test_closed_weekday_without_date_returns_false() -> None:
    """没有 start_date 算不出星期，不猜。"""
    assert _closed_weekday("mon", 1, None) is False


def test_reschedule_moves_stop_to_open_day() -> None:
    """周一闭馆的站点挪到周二。"""
    plan = _plan([
        [_stop(1)],  # 周一
        [_stop(2)],  # 周二
    ])
    rules = {1: "mon", 2: "none"}
    changed = _reschedule_or_replace(
        plan, closed_of=lambda pid: rules.get(pid, "none"), start_date="2026-12-21")
    assert changed is True
    day1_ids = [s["poi_id"] for s in plan["days"][0]["stops"]]
    day2_ids = [s["poi_id"] for s in plan["days"][1]["stops"]]
    assert 1 not in day1_ids, "周一闭馆的点应挪走"
    assert 1 in day2_ids


def test_reschedule_drops_when_all_days_closed() -> None:
    """所有天都闭馆 → 删掉（不交付闭馆行程）。"""
    plan = _plan([[_stop(1)]])
    changed = _reschedule_or_replace(
        plan, closed_of=lambda pid: "daily", start_date="2026-12-21")
    assert changed is True
    assert plan["days"][0]["stops"] == []


def test_reschedule_keeps_meal_stops() -> None:
    """餐饮占位不参与闭馆挪动（它没有 poi_id）。"""
    plan = _plan([[_stop(1, category="meal")]])
    changed = _reschedule_or_replace(
        plan, closed_of=lambda pid: "daily", start_date="2026-12-21")
    assert changed is False
    assert len(plan["days"][0]["stops"]) == 1


def test_reschedule_noop_without_lookup() -> None:
    plan = _plan([[_stop(1)]])
    assert _reschedule_or_replace(plan, closed_of=None) is False
