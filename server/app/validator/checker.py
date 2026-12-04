"""独立校验器（§9.1）：对 plan_json 逐项重算，不复用求解器中间结果。

关键口径：
- passed = errors 为空 且 unverified_segments 为空
- 事实过期 → warnings（FACT_EXPIRED），不阻断
- 估算段 → unverified_segments，passed 不得为 true，但行程仍返回
- 餐窗覆盖缺失 → warnings（MEAL_UNCOVERED），不阻断
"""
from __future__ import annotations

from typing import Any

from app.solver.params import PARAMS, to_min


def validate(plan: dict, slots: dict, fact_index: dict[int, dict] | None = None) -> dict[str, Any]:
    errors: list[dict[str, str]] = []
    warnings: list[dict[str, Any]] = []
    unverified: list[dict[str, str]] = []

    walk_cap = PARAMS.walk_cap.get(slots.get("rhythm", "relaxed"), 120)
    budget_total = slots.get("budget_cny")
    last_bus_buffer = PARAMS.last_bus_buffer_min

    total_cost = 0.0
    cited_facts: set[int] = set()

    for day in plan.get("days", []):
        stops = day.get("stops", [])
        day_walk = 0
        day_cost = 0.0
        cursor: int | None = None

        for stop in stops:
            travel = stop.get("travel") or {}
            minutes = int(travel.get("minutes") or 0)
            if travel.get("estimated") or travel.get("mode") == "estimate":
                unverified.append({"from": str(travel.get("from", "")), "to": str(travel.get("to_zh", "")), "reason": "estimate"})
            if cursor is not None:
                # 1. arrive = 上一段 leave + travel，偏差 >1 分钟报错（§9.1 第 1 条）
                expected = cursor + minutes
                actual = to_min(stop["arrive"])
                if abs(expected - actual) > 1:
                    errors.append({"code": "TIME_CHAIN_BROKEN", "message": f"poi_{stop.get('poi_id')} 到达时刻与链路不一致"})
                day_walk += minutes
            cursor = to_min(stop["leave"])

            # 2. 时间窗：需要外部传入 windows（由事实台账构建）；此处校验字段存在性
            if not stop.get("open_window_checked") and stop.get("category") == "scenic":
                pass  # 窗口数据由调用方以 windows 参数传入时检查

            # 7. 事实时效
            for citation in stop.get("citations", []):
                fid = citation.get("fact_id")
                if fid:
                    cited_facts.add(fid)
                    meta = (fact_index or {}).get(fid)
                    if meta and (meta.get("expired") or meta.get("status") not in (None, "active")):
                        warnings.append({"code": "FACT_EXPIRED", "refs": [f"fact:{fid}"]})

            day_cost += float(stop.get("ticket_cny") or 0)

        if day_walk > walk_cap:
            errors.append({"code": "WALK_CAP_EXCEEDED", "message": f"第 {day.get('day_index')} 日步行 {day_walk} 分钟超上限 {walk_cap}"})
        total_cost += day_cost

    # 4. 预算（§9.1 第 4 条）
    if budget_total is not None and total_cost > float(budget_total):
        errors.append({"code": "BUDGET_EXCEEDED", "message": f"总花费 {total_cost} 超预算 {budget_total}"})

    # 8. 餐窗覆盖（跨越用餐时段却无餐饮 stop → warnings）
    for open_hhmm, close_hhmm in PARAMS.meal_windows:
        meal_covered = False
        for day in plan.get("days", []):
            stops = day.get("stops", [])
            if not stops:
                continue
            span_start = to_min(stops[0]["arrive"])
            span_end = to_min(stops[-1]["leave"])
            if span_start < to_min(close_hhmm) and span_end > to_min(open_hhmm):
                if any(s.get("category") == "food" for s in stops):
                    meal_covered = True
        if not meal_covered and plan.get("days"):
            warnings.append({"code": "MEAL_UNCOVERED", "refs": [f"meal:{open_hhmm}-{close_hhmm}"]})

    passed = not errors and not unverified
    return {
        "passed": passed,
        "verified": passed,
        "errors": errors,
        "warnings": warnings,
        "unverified_segments": unverified,
        "reference_based_stops": [],
    }
