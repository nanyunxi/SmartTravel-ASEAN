"""局部重排领域层（C2 契约，§7.5 / §8.6）。

设计要点：
- 契约与前端 web/src/api/types.ts 对齐：ReplanChangeType 七种、locked_day 字段、
  业务错误码 LOCKED_DAY_CONFLICT。
- 本层只操作 plan_json/request_json 两份 JSON 结构，不依赖求解器进程；
  真机重排的求解分支由 itinerary 路由在事务内调用求解器后回填。
- 天级锁定守卫优先于一切增删换：locked_day=True 时 add/remove/swap 一律拒绝；
  lock_day/unlock_day 与 per-point lock/unlock 仍允许。
"""
from __future__ import annotations

from typing import Any, Literal

ReplanChangeType = Literal[
    "add_poi", "remove_poi", "lock", "unlock", "lock_day", "unlock_day", "swap_poi"
]
VALID_CHANGE_TYPES: frozenset[str] = frozenset(ReplanChangeType.__args__)  # type: ignore[attr-defined]

# 会改动日程结构的变更，受 locked_day 约束
STRUCTURAL_CHANGES: frozenset[str] = frozenset({"add_poi", "remove_poi", "swap_poi"})


def check_locked_day(plan: dict[str, Any], change_type: str, day_index: int) -> None:
    """锁定天守卫：返回 None 表示放行，否则抛出由路由层转换为 ApiError。

    刻意不在本层 import ApiError：保持领域层可独立单测，路由层捕获 ValueError。
    """
    if change_type not in VALID_CHANGE_TYPES:
        raise ValueError("INVALID_CHANGE_TYPE")
    if change_type not in STRUCTURAL_CHANGES:
        return
    days = plan.get("days", [])
    if not (1 <= day_index <= len(days)):
        raise ValueError("INVALID_DAY")
    if days[day_index - 1].get("locked_day"):
        raise ValueError("LOCKED_DAY_CONFLICT")


def apply_lock_change(plan: dict[str, Any], change: dict[str, Any]) -> str:
    """应用 lock_day / unlock_day / lock / unlock 四类状态变更，返回 note key。

    调用前应已通过 check_locked_day。per-point 锁定同时维护 request_json.must_visit。
    """
    change_type = str(change.get("type", ""))
    day_index = int(change.get("day_index") or 1)
    days = plan.get("days", [])
    if not (1 <= day_index <= len(days)):
        raise ValueError("INVALID_DAY")
    day = days[day_index - 1]

    if change_type == "lock_day":
        day["locked_day"] = True
        return "lock_day"
    if change_type == "unlock_day":
        day["locked_day"] = False
        return "unlock_day"

    poi_id = change.get("poi_id")
    if poi_id is None:
        raise ValueError("STOP_NOT_FOUND")
    stop = next((s for s in day.get("stops", []) if s.get("poi_id") == poi_id), None)
    if stop is None:
        raise ValueError("STOP_NOT_FOUND")
    stop["locked"] = change_type == "lock"
    return change_type


def replan_diff(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    """对照 §7.5 计算 diff：changed_ratio 与 unaffected_field_stability。

    口径（与设计文档一致）：
    - 分子 = 受影响 stop 数（到达/离开时刻、所在日、顺序任一变化，或增删）。
    - 分母 = 重排前总 stop 数。
    - 未受影响 stop 的到离时刻/所在日/顺序不变率 = unaffected_field_stability。
    """
    def flatten(plan: dict[str, Any]) -> list[dict[str, Any]]:
        return [
            {
                "poi_id": s.get("poi_id"),
                "arrive": s.get("arrive"),
                "leave": s.get("leave"),
                "seq": s.get("seq"),
                "day": d.get("day_index"),
            }
            for d in plan.get("days", [])
            for s in d.get("stops", [])
        ]

    old_stops = flatten(before)
    new_stops = flatten(after)
    new_by_id: dict[Any, dict[str, Any]] = {}
    for s in new_stops:
        new_by_id.setdefault(s["poi_id"], s)

    fields = ("arrive", "leave", "day", "seq")
    unchanged_old = [
        s for s in old_stops
        if s["poi_id"] in new_by_id and all(new_by_id[s["poi_id"]][f] == s[f] for f in fields)
    ]
    removed = [s for s in old_stops if s["poi_id"] not in new_by_id]
    added = [s for s in new_stops if s["poi_id"] not in {o["poi_id"] for o in old_stops}]
    changed_total = len(old_stops) - len(unchanged_old) + len(added)
    stability_base = max(1, len(old_stops) - len(removed))
    return {
        "changed_stops": changed_total,
        "unchanged_stops": max(0, len(new_stops) - changed_total),
        "total_stops": len(new_stops),
        "changed_ratio": round(changed_total / len(old_stops), 2) if old_stops else 0.0,
        "unaffected_field_stability": round(len(unchanged_old) / stability_base, 2),
    }
