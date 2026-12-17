"""修复器（设计文档 §5.6 Repairer）。

**纪律**：
- 修复**不调 LLM**，全部确定性、幂等（`recompute_*` 类动作重跑不会越改越差）；
- 修复次数上限 `MAX_REPAIRS = 2`，同一 ruleId 重复触发即中止（防震荡）；
- 每个动作写入 `RepairLog`，前端可展开「已自动调整」；
- 修不好就如实 `degraded`，**不得静默交付**（G2）。

本版实现的是**不依赖新增数据字段**的那批动作：
`recompute_chain` / `recompute_leg` / `drop_or_compress` / `fix_label` /
`clamp_stay` / `insert_meal`。

需要人工补数据或产品决策的动作（`swap_indoor` 依赖 POI `indoor` 字段、
`split_cross_city` 依赖住宿锚点决策）**只记录不执行**，交由 `degraded` 明示。
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Callable

from app.solver.params import PARAMS, to_hhmm, to_min
from app.validator.time_chain import entry_buffer
from app.validator.verdict import RULE_FIX_HINTS, Issue, RepairLog, Verdict, decide_status

logger = logging.getLogger("zhiyou.validator.repair")

#: 修复轮次上限（§5.6）。
MAX_REPAIRS = 2
#: 本版真正执行的修复动作；其余动作只记录（缺数据/需产品决策）。
EXECUTABLE_HINTS: frozenset[str] = frozenset({
    "recompute_chain", "recompute_leg", "drop_or_compress",
    "fix_label", "clamp_stay", "insert_meal",
})


@dataclass
class RepairResult:
    """一次修复的产出。"""

    plan: dict
    verdict: Verdict
    applied: list[RepairLog]

    @property
    def changed(self) -> bool:
        return bool(self.applied)


def _recompute_chain(plan: dict, travel_of: Callable) -> bool:
    """按链式公式重写每天的 arrive/leave（幂等）。

    只调整时刻，不动站点集合与顺序——顺序问题由 `drop_or_compress` /
    求解器负责，这里越权会掩盖真实缺陷。
    """
    changed = False
    for day in plan.get("days", []) or []:
        stops = day.get("stops") or []
        if not stops:
            continue
        t = to_min(str(day.get("start_time") or PARAMS.day_start))
        prev: dict | None = None
        for stop in stops:
            minutes, _mode, _dist, _est = travel_of(prev, stop)
            buf = entry_buffer(str(stop.get("category") or "scenic"))
            arrive = t + int(minutes or 0) + buf
            stay = int(stop.get("stay_minutes") or 0)
            depart = arrive + stay
            new_arrive, new_leave = to_hhmm(arrive), to_hhmm(depart)
            if stop.get("arrive") != new_arrive or stop.get("leave") != new_leave:
                stop["arrive"] = new_arrive
                stop["leave"] = new_leave
                changed = True
            travel = stop.setdefault("travel", {})
            travel["buffer_minutes"] = buf
            t = depart
            prev = stop
        day["end_time"] = to_hhmm(t) if stops else day.get("start_time")
    return changed


def _drop_or_compress(plan: dict, day_end: str) -> bool:
    """末站超时：先压缩到停留下限，仍超则删末站（§5.6）。"""
    changed = False
    limit = to_min(day_end)
    for day in plan.get("days", []) or []:
        stops = day.get("stops") or []
        # 反复检查：删一个后可能仍超，直到满足或只剩 1 站
        while len(stops) > 1:
            last = stops[-1]
            leave = to_min(str(last.get("leave") or day.get("start_time") or "00:00"))
            if leave <= limit:
                break
            # 先尝试压缩到下限（默认下限 = 原停留的一半，不低于 30 分钟）
            stay = int(last.get("stay_minutes") or 0)
            floor = max(30, stay // 2)
            if stay > floor:
                last["stay_minutes"] = floor
                arrive = to_min(str(last.get("arrive") or "00:00"))
                last["leave"] = to_hhmm(arrive + floor)
                day["end_time"] = last["leave"]
                changed = True
                if arrive + floor <= limit:
                    break
                continue
            # 压缩到底仍超：删掉末站
            stops.pop()
            day["end_time"] = (stops[-1].get("leave") if stops else day.get("start_time"))
            changed = True
    return changed


def _fix_label(plan: dict) -> bool:
    """清除非住宿站点上的住宿标签（§5.8 / §4.1 不变量 7）。"""
    changed = False
    for day in plan.get("days", []) or []:
        for stop in day.get("stops") or []:
            if stop.get("category") in ("lodge", "lodging"):
                continue
            if stop.pop("lodging_area", None) is not None:
                changed = True
            if stop.pop("lodging_advice", None) is not None:
                changed = True
    return changed


def _clamp_stay(plan: dict) -> bool:
    """把停留时长裁剪到合理区间（§5.6 clamp_stay）。

    区间来源：POI 库的 `stay_minutes` 是默认值；这里做保守裁剪——
    低于 20 分钟（走马观花）抬到 20，高于 300 分钟（一整天一个点）压到 300。
    """
    changed = False
    for day in plan.get("days", []) or []:
        for stop in day.get("stops") or []:
            if stop.get("category") in ("meal", "food", "lodge", "lodging"):
                continue
            stay = int(stop.get("stay_minutes") or 0)
            clamped = max(20, min(300, stay))
            if clamped != stay:
                stop["stay_minutes"] = clamped
                changed = True
    return changed


def _insert_meal(plan: dict) -> bool:
    """跨午餐时段却没有 meal stop 时补一个（§5.6 insert_meal）。

    定位取"当日活动集中区域中心"——这里用相邻两站的中点，避免凭空造坐标。
    """
    changed = False
    lunch_open, lunch_close = PARAMS.meal_windows[0]
    lo, hi = to_min(lunch_open), to_min(lunch_close)
    for day in plan.get("days", []) or []:
        stops = day.get("stops") or []
        if not stops:
            continue
        if any(s.get("category") in ("meal", "food") for s in stops):
            continue
        # 行程是否覆盖午餐时段
        span_start = to_min(str(stops[0].get("arrive") or "00:00"))
        span_end = to_min(str(stops[-1].get("leave") or "00:00"))
        if not (span_start < hi and span_end > lo):
            continue
        # 找第一个"离开时刻已过午餐窗开始"的站点，在其后插午餐
        insert_at = len(stops)
        for idx, stop in enumerate(stops):
            if to_min(str(stop.get("leave") or "00:00")) >= lo:
                insert_at = idx + 1
                break
        prev_stop = stops[insert_at - 1]
        at = max(lo, to_min(str(prev_stop.get("leave") or "00:00")))
        minutes = int(PARAMS.meal_minutes.get("lunch", 60))
        meal = {
            "seq": 0, "poi_id": None, "name_zh": "午餐（自行安排）",
            "category": "meal", "arrive": to_hhmm(at), "leave": to_hhmm(at + minutes),
            "stay_minutes": minutes, "walk_minutes": 0,
            "travel": {"mode": "walking", "minutes": 0, "distance_m": 0,
                       "from": "meal", "from_zh": "", "to_zh": "午餐", "estimated": False,
                       "buffer_minutes": 0, "wait_minutes": 0},
            "ticket_cny": 0.0, "ticket_note": None, "ticket_known": True,
            "citations": [], "warnings": [], "locked": False,
        }
        stops.insert(insert_at, meal)
        for seq, s in enumerate(stops, start=1):
            s["seq"] = seq
        changed = True
    return changed


#: fixHint → 执行函数（需要额外参数的用 lambda 适配）
def _apply_hint(hint: str, plan: dict, travel_of: Callable) -> bool:
    if hint in ("recompute_chain", "recompute_leg"):
        return _recompute_chain(plan, travel_of)
    if hint == "drop_or_compress":
        return _drop_or_compress(plan, PARAMS.day_end)
    if hint == "fix_label":
        return _fix_label(plan)
    if hint == "clamp_stay":
        return _clamp_stay(plan)
    if hint == "insert_meal":
        return _insert_meal(plan)
    return False


def repair(
    plan: dict,
    verdict: Verdict,
    *,
    travel_of: Callable,
    revalidate: Callable[[dict], dict],
    max_repairs: int = MAX_REPAIRS,
) -> RepairResult:
    """按 fixHint 修复，最多 `max_repairs` 轮，每轮后重新校验（§5.6）。

    Args:
        plan: 待修复的 plan（就地修改）。
        verdict: 当前裁决（含 issues）。
        travel_of: 链式重算用的路段回调。
        revalidate: `plan -> report`，修复后重新校验。
        max_repairs: 轮次上限（默认 2）。

    Returns:
        `RepairResult`：修复后的 plan、新 verdict、动作日志。
    """
    applied: list[RepairLog] = []
    seen_rules: set[str] = set()
    current = verdict

    for attempt in range(1, max_repairs + 1):
        hard = [i for i in current.issues if i.level == "hard"]
        if not hard:
            break
        # 只对"本版可执行"的 hint 动手；其余保留到 degraded 明示
        actionable: list[Issue] = [
            i for i in hard
            if (i.fix_hint or RULE_FIX_HINTS.get(i.rule_id, "")) in EXECUTABLE_HINTS
        ]
        if not actionable:
            logger.info("repair_no_actionable",
                        extra={"extra_fields": {"rules": [i.rule_id for i in hard]}})
            break
        # 防震荡：同一 ruleId 第二轮即中止
        fresh = [i for i in actionable if i.rule_id not in seen_rules]
        if not fresh:
            logger.info("repair_oscillation_guard",
                        extra={"extra_fields": {"rules": sorted(seen_rules)}})
            break

        changed_any = False
        for issue in fresh:
            seen_rules.add(issue.rule_id)
            hint = issue.fix_hint or RULE_FIX_HINTS.get(issue.rule_id, "")
            try:
                changed = _apply_hint(hint, plan, travel_of)
            except Exception as exc:  # 修复失败不应把整条链路带崩
                logger.warning("repair_action_failed",
                               extra={"extra_fields": {"hint": hint, "err": str(exc)}})
                changed = False
            if changed:
                changed_any = True
                applied.append(RepairLog(
                    attempt=attempt, rule_id=issue.rule_id, action=hint,
                    target=issue.target, before=issue.message, after="已按规则调整",
                ))

        if not changed_any:
            break

        report = revalidate(plan)
        from app.validator.checker import build_verdict

        # `repaired=True` 的语义是"确实执行过修复动作"，不是"已经修好"。
        # 是否真的修好由 decide_status 依据"重校验后 hard 是否清零"判断——
        # 只要还有 hard 失败，状态就是 degraded。
        current = build_verdict(plan, {}, report=report, repaired=True)
        current.repairs = list(applied)

    # 最终状态：修好了 → repaired；没修好 → degraded（绝不改写为 pass）
    final_status = decide_status(current.issues, repaired=bool(applied))
    current.status = final_status
    current.repairs = applied
    return RepairResult(plan=plan, verdict=current, applied=applied)
