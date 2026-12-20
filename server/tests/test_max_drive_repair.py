"""单日乘车上限规则与修复（设计文档 §5.4 max_drive_per_day / §5.6 drop_farthest）。

背景：13 条 ruleId 里 `max_drive_per_day` 此前是「无修复动作」——
一天车程超 180 分钟只能判 degraded，无法自动处理。本次补齐：
- 校验器产出 `MAX_DRIVE_EXCEEDED`（映射到 ruleId `max_drive_per_day`）；
- 修复器实现 `drop_farthest`：按车程贡献从大到小删非锁定、非餐饮站点。
"""
from __future__ import annotations

import os

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

from app.validator.checker import validate  # noqa: E402
from app.validator.repair import (  # noqa: E402
    EXECUTABLE_HINTS,
    MAX_DRIVE_PER_DAY_MIN,
    _day_drive_minutes,
    _drop_farthest,
)
from app.validator.verdict import LEGACY_CODE_TO_RULE, RULE_FIX_HINTS  # noqa: E402


def _stop(pid: int, minutes: int = 0, *, mode="transit", locked=False,
          category="scenic", arrive="09:00", leave="10:00") -> dict:
    return {
        "poi_id": pid, "name_zh": f"点{pid}", "category": category,
        "arrive": arrive, "leave": leave, "stay_minutes": 60,
        "walk_minutes": 0, "locked": locked,
        "travel": {"mode": mode, "minutes": minutes, "distance_m": minutes * 500,
                   "from": "origin", "from_zh": "", "to_zh": f"点{pid}",
                   "estimated": False, "buffer_minutes": 0, "wait_minutes": 0},
        "ticket_cny": 0.0, "ticket_known": True, "citations": [], "warnings": [],
    }


def _plan(stops: list[dict]) -> dict:
    return {"days": [{"day_index": 1, "start_time": "09:00", "end_time": "18:00",
                      "stops": stops, "walk_minutes": 0, "cost_cny": 0.0}]}


# ---------------- 规则接线 ----------------

def test_rule_has_fix_hint_and_is_executable() -> None:
    """max_drive_per_day 必须既有 fixHint 又可执行（本次补齐的核心断言）。"""
    assert RULE_FIX_HINTS["max_drive_per_day"] == "drop_farthest"
    assert "drop_farthest" in EXECUTABLE_HINTS


def test_legacy_code_maps_to_rule() -> None:
    assert LEGACY_CODE_TO_RULE["MAX_DRIVE_EXCEEDED"] == "max_drive_per_day"


# ---------------- 校验器产出 ----------------

def test_day_drive_minutes_excludes_walking() -> None:
    """车程只算乘车，步行段不计入（步行由 walk_cap 单独管）。"""
    day = {"stops": [_stop(1, 100), _stop(2, 50, mode="walking"), _stop(3, 30)]}
    assert _day_drive_minutes(day) == 130


def test_validate_flags_max_drive_exceeded() -> None:
    """单日乘车超上限 → MAX_DRIVE_EXCEEDED（hard）。"""
    stops = [_stop(1, 100), _stop(2, 100)]  # 200 > 180
    report = validate(_plan(stops), {"rhythm": "relaxed", "party": {"adults": 1}})
    codes = [e["code"] for e in report["errors"]]
    assert "MAX_DRIVE_EXCEEDED" in codes


def test_validate_passes_under_limit() -> None:
    """未超限不报（避免误伤正常行程）。"""
    stops = [_stop(1, 60), _stop(2, 60)]  # 120 < 180
    report = validate(_plan(stops), {"rhythm": "relaxed", "party": {"adults": 1}})
    codes = [e["code"] for e in report["errors"]]
    assert "MAX_DRIVE_EXCEEDED" not in codes


def test_verdict_marks_max_drive_as_repairable() -> None:
    """verdict 里该规则带 fixHint（说明可自动修复，不是无解）。"""
    stops = [_stop(1, 100), _stop(2, 100)]
    report = validate(_plan(stops), {"rhythm": "relaxed", "party": {"adults": 1}})
    issues = report["verdict"]["issues"]
    hit = [i for i in issues if i["ruleId"] == "max_drive_per_day"]
    assert hit, f"应有 max_drive_per_day，实际 {[i['ruleId'] for i in issues]}"
    assert hit[0]["fixHint"] == "drop_farthest"


# ---------------- 修复动作 ----------------

def test_drop_farthest_removes_expensive_stop() -> None:
    """超限时删掉车程贡献最大的站点，直到回到上限内。"""
    stops = [_stop(1, 10), _stop(2, 120), _stop(3, 100)]  # 230 > 180
    plan = _plan(stops)
    assert _drop_farthest(plan) is True
    remaining = plan["days"][0]["stops"]
    ids = [s["poi_id"] for s in remaining]
    assert 2 not in ids, "应删掉车程最大的 2 号点"
    assert _day_drive_minutes(plan["days"][0]) <= MAX_DRIVE_PER_DAY_MIN


def test_drop_farthest_keeps_locked_stops() -> None:
    """锁定站点（用户明确说必去）不能被删。"""
    stops = [_stop(1, 150, locked=True), _stop(2, 100)]  # 250 > 180
    plan = _plan(stops)
    _drop_farthest(plan)
    ids = [s["poi_id"] for s in plan["days"][0]["stops"]]
    assert 1 in ids, "锁定点必须保留"


def test_drop_farthest_keeps_meal_stops() -> None:
    """餐饮占位不删（删了会触发 MEAL_UNCOVERED，制造新问题）。"""
    stops = [_stop(1, 150), _stop(2, 60, category="meal"), _stop(3, 50)]
    plan = _plan(stops)
    _drop_farthest(plan)
    cats = [s["category"] for s in plan["days"][0]["stops"]]
    assert "meal" in cats


def test_drop_farthest_keeps_at_least_one_stop() -> None:
    """每天至少保留 1 站——删空比超车程更糟。"""
    stops = [_stop(1, 300)]
    plan = _plan(stops)
    _drop_farthest(plan)
    assert len(plan["days"][0]["stops"]) == 1


def test_drop_farthest_noop_when_within_limit() -> None:
    """未超限时不做任何改动（幂等）。"""
    stops = [_stop(1, 50), _stop(2, 50)]
    plan = _plan(stops)
    assert _drop_farthest(plan) is False
    assert len(plan["days"][0]["stops"]) == 2
