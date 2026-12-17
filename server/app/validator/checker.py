"""独立校验器（设计文档 §9.1）：对 plan_json 逐项重算，不复用求解器中间结果。

关键口径：
- passed = errors 为空 且 unverified_segments 为空
- 事实过期 → warnings（FACT_EXPIRED），不阻断
- 估算段 → unverified_segments，passed 不得为 true，但行程仍返回
- 餐窗覆盖缺失 → warnings（MEAL_UNCOVERED），不阻断
- **空行程不是可行方案**：任一天没有站点记 EMPTY_DAY；所有天都空再记 EMPTY_PLAN。
  没有站点就不存在"时段"，此前各项检查零次执行会真空通过，0 站行程因此拿到最高信任背书。

扩展：`windows` 由台账层传入（poi_id -> 时间窗），用于独立重算到达/离开是否越界；
`windows` 缺省时跳过窗口检查，保持与旧签名兼容。
"""
from __future__ import annotations

from typing import Any

from app.solver.params import PARAMS, to_min
from app.validator.time_chain import verify_chain, verify_leg_from
from app.validator.verdict import Issue, Verdict, decide_status, normalize_issues


def _travel_of_factory(plan_stops_by_day: dict[int, list[dict]]) -> Any:
    """构造供链式复核用的 `travel_of` 回调：直接读 plan 里已记录的路段。

    复核的意义是"不信任写入方"——但路网时长本身来自求解器的 TravelMatrix，
    这里复核的是**时间是否按链式公式推出**，而不是重新拉一遍路网
    （重拉会引入网络不确定性，且与 `travel_anomaly` 自检重复）。
    """
    def _travel(prev: dict | None, cur: dict) -> tuple[int, str, int, bool]:
        travel = cur.get("travel") or {}
        minutes = int(travel.get("minutes") or 0)
        mode = str(travel.get("mode") or "transit")
        dist = int(travel.get("distance_m") or 0)
        est = bool(travel.get("estimated"))
        return minutes, mode, dist, est

    return _travel


def build_verdict(
    plan: dict,
    slots: dict,
    *,
    report: dict[str, Any] | None = None,
    day_starts: dict[int, str] | None = None,
    repairs: list[dict] | None = None,
    repaired: bool = False,
) -> Verdict:
    """把校验报告 + 链式复核结果汇成 `Verdict`（§5.5）。

    在旧 `validate()` 之上**追加**两类此前缺失的硬检查：
    - `time_chain_mismatch`：到达时刻必须等于链式推算值；
    - `leg_from_mismatch`：路段起点必须是上一站（首站除外）。
    这两条正是文档 §1.1 缺陷 1/2 的规则化，此前只有一次性布尔结论。
    """
    rep = report or {}
    raw_issues: list[dict[str, Any]] = []
    for err in rep.get("errors") or []:
        raw_issues.append(dict(err))
    for warn in rep.get("warnings") or []:
        item = dict(warn)
        item.setdefault("level", "soft")
        item.setdefault("ruleId", item.get("code", ""))
        raw_issues.append(item)

    issues = normalize_issues(raw_issues)

    # 链式复核（逐天）：到达时刻与路段起点
    starts = day_starts or {}
    for day in plan.get("days", []) or []:
        stops = day.get("stops") or []
        if not stops:
            continue
        day_index = int(day.get("day_index") or 0)
        day_start = starts.get(day_index) or str(day.get("start_time") or "")
        if day_start:
            for raw in verify_chain(stops, day_start=day_start,
                                    travel_of=_travel_of_factory({})):
                issues.append(Issue.from_dict(raw))
        for raw in verify_leg_from(stops):
            issues.append(Issue.from_dict(raw))

    status = decide_status(issues, repaired=repaired)
    return Verdict(
        status=status,
        issues=issues,
        repairs=[],
        checked_at=str(rep.get("checked_at") or ""),
    )


def validate(
    plan: dict,
    slots: dict,
    fact_index: dict[int, dict] | None = None,
    windows: dict[int, dict] | None = None,
) -> dict[str, Any]:
    errors: list[dict[str, str]] = []
    warnings: list[dict[str, Any]] = []
    unverified: list[dict[str, str]] = []

    rhythm = slots.get("rhythm", "relaxed")
    elders = int(slots.get("party", {}).get("elders", 0))
    strength = slots.get("strength")
    walk_cap = int(PARAMS.walk_cap.get(rhythm, 120))
    if elders > 0:
        walk_cap = int(walk_cap * PARAMS.elder_factor)
    if strength == "weak":
        walk_cap = int(walk_cap * 0.7)
    budget_total = slots.get("budget_cny")

    def meal_max(stop_count: int) -> float:
        """餐饮估算上限（与前端口径一致，仅用于预算判定，不写入 cost_cny）。"""
        if not stop_count:
            return 0.0
        per = slots.get("budget_per_day_cny")
        if per is not None and per <= 300:
            tier = (15.0, 30.0)
        elif per is not None and per <= 600:
            tier = (30.0, 60.0)
        else:
            tier = (50.0, 100.0)
        heads = elders + int(slots.get("party", {}).get("adults", 1)) + int(slots.get("party", {}).get("children", 0))
        return tier[1] * 2 * heads

    total_cost = 0.0
    cited_facts: set[int] = set()
    reference_stops: list[int] = []
    days = plan.get("days", [])
    stop_count = sum(len(day.get("stops", [])) for day in days)

    for day in days:
        stops = day.get("stops", [])
        day_walk = 0
        cursor: int | None = None

        # 空天：没有任何站点。这一天不存在可校验的时段，必须记 error——
        # 否则下面所有检查零次执行，errors 为空会被判成"全部有官方硬依据"。
        if not stops:
            errors.append({"code": "EMPTY_DAY", "message": f"第 {day.get('day_index')} 天没有任何站点"})
            continue

        for stop in stops:
            poi_id = stop.get("poi_id")
            travel = stop.get("travel") or {}
            minutes = int(travel.get("minutes") or 0)
            # 段间缓冲与餐窗对齐等待都要计入链路重算，否则加入可执行性缓冲后
            # 每一个非首站都会被误判成 TIME_CHAIN_BROKEN。
            buffer_min = int(travel.get("buffer_minutes") or 0)
            wait_min = int(travel.get("wait_minutes") or 0)
            if travel.get("estimated") or travel.get("mode") == "estimate":
                unverified.append({"from": str(travel.get("from", "")), "to": str(travel.get("to_zh", "")), "reason": "estimate"})
            if cursor is not None:
                expected = cursor + minutes + buffer_min + wait_min
                actual = to_min(stop["arrive"])
                if abs(expected - actual) > 1:
                    errors.append({"code": "TIME_CHAIN_BROKEN", "message": f"poi_{poi_id} 到达时刻与链路不一致"})
                day_walk += minutes if travel.get("mode") == "walking" else 0
            cursor = to_min(stop["leave"])

            # 2. 时间窗：到达 >= open，离开 <= entry_cutoff
            win = (windows or {}).get(poi_id)
            if win:
                if to_min(stop["arrive"]) < int(win["open"]):
                    errors.append({"code": "WINDOW_VIOLATION", "message": f"poi_{poi_id} 早于开放时段"})
                if to_min(stop["leave"]) > int(win["entry_cutoff"]):
                    errors.append({"code": "WINDOW_VIOLATION", "message": f"poi_{poi_id} 晚于停止入场时段"})
                if win.get("grade") == "reference":
                    reference_stops.append(poi_id)
                if win.get("multi"):
                    warnings.append({"code": "MULTI_SOURCE", "refs": [str(x) for x in win.get("fact_ids", [])]})

            day_walk += int(stop.get("walk_minutes") or 0)

            # 6. 引用事实必须存在且原文非空
            for citation in stop.get("citations", []):
                fid = citation.get("fact_id")
                if fid:
                    cited_facts.add(int(fid))
                    meta = (fact_index or {}).get(int(fid))
                    if meta is None:
                        errors.append({"code": "CITATION_BROKEN", "message": f"引用 {fid} 无法回跳"})
                    elif meta.get("status") != "active" and not meta.get("expired"):
                        errors.append({"code": "CITATION_BROKEN", "message": f"引用 {fid} 状态不可用"})
                    elif meta.get("expired"):
                        warnings.append({"code": "FACT_EXPIRED", "refs": [f"fact:{fid}"]})

        if day_walk > walk_cap:
            errors.append({"code": "WALK_CAP_EXCEEDED", "message": f"第 {day.get('day_index')} 日步行 {day_walk} 分钟超上限 {walk_cap}"})
        total_cost += float(day.get("cost_cny") or 0) + meal_max(
            len([s for s in stops if s.get("category") != "meal"]))

    # 整份行程一个站点都没有：比 EMPTY_DAY 更明确的一条，供前端给"排不进任何站点"的文案
    if days and stop_count == 0:
        errors.append({"code": "EMPTY_PLAN", "message": "行程没有任何站点，不能视为可行方案"})

    # 4. 预算（§9.1 第 4 条）
    if budget_total is not None and total_cost > float(budget_total):
        errors.append({"code": "BUDGET_EXCEEDED", "message": f"总花费 {total_cost} 超预算 {budget_total}"})

    # 6. 锁定 POI 全部存在
    for poi_id in slots.get("must_visit") or []:
        present = any(s.get("poi_id") == poi_id for day in plan.get("days", []) for s in day.get("stops", []))
        if not present:
            errors.append({"code": "LOCK_MISSING", "message": f"锁定点位 {poi_id} 缺失"})

    # 8. 餐窗覆盖
    # 口径：只有「行程真的延伸到这个餐窗」时，才要求该餐窗有餐饮站点。
    # 原实现不管行程到几点都要求午/晚两个餐窗都被覆盖，于是 15:00 结束的行程
    # 永远报 meal:17:30-19:30 未覆盖——晚餐时段根本不在规划范围内，
    # 这个 warning 是噪声，且会一直压着行程状态不放（实测桂林单城 2/2 天有餐仍报）。
    for open_hhmm, close_hhmm in PARAMS.meal_windows:
        win_open, win_close = to_min(open_hhmm), to_min(close_hhmm)
        # 该餐窗是否落在任一有站点的日内（行程覆盖到了这个时段）
        window_in_scope = False
        meal_covered = False
        for day in plan.get("days", []):
            stops = day.get("stops", [])
            if not stops:
                continue
            span_start = to_min(stops[0]["arrive"])
            span_end = to_min(stops[-1]["leave"])
            if span_start < win_close and span_end > win_open:
                window_in_scope = True
                if any(s.get("category") in ("food", "meal") for s in stops):
                    meal_covered = True
        if window_in_scope and not meal_covered:
            warnings.append({"code": "MEAL_UNCOVERED", "refs": [f"meal:{open_hhmm}-{close_hhmm}"]})

    passed = not errors and not unverified
    # 兼容层：旧字段（errors/warnings/unverified_segments）原样保留，
    # 前端与 fsm 模板仍按旧 code 匹配；新增 `verdict` 提供可定位条目与状态机。
    verdict = build_verdict(plan, slots, report={
        "errors": errors, "warnings": warnings, "checked_at": "",
    })
    return {
        "passed": passed,
        "verified": passed,
        "errors": errors,
        "warnings": warnings,
        "unverified_segments": unverified,
        "reference_based_stops": reference_stops,
        # 站点总数：status_from_report 与 render_explanation 靠它识别"0 站"，
        # 不必再各自遍历 plan（它们此前拿不到 plan，只能真空判 validated）。
        "stop_count": stop_count,
        # 裁决（§5.5）：status=pass|repaired|degraded，issues 带 ruleId/target/fixHint。
        # **禁止静默通过**：degraded 时前端必须展示 issues（§4.1 不变量 6）。
        "verdict": verdict.as_dict(),
    }
