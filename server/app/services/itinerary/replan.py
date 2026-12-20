"""结构变更的局部重排：只重解受影响的那一天，其余天冻结。

支持变更类型：`add_poi` / `remove_poi` / `swap_poi` / `change_days`。

关键契约
--------
- **`add_poi` 默认不丢站**：加新点必须保留当天全部既有站点，排不下就 `NO_FIT`。
  用户确认后可带 `allow_drop_existing`（换天场景）或 `relax_poi_cap`（放宽上限）重试。
- **不擅自换天**：`allow_day_fallback=false` 时只在用户指定的那天试，
  否则「加到第 1 天」会变成「悄悄加到第 2 天」，用户不知道行程被改了哪一天。
"""



from __future__ import annotations

from sqlalchemy.orm import Session

from app.facts import ledger
from app.models import Itinerary, Poi
from app.schemas.slots import SlotsIn

# 跨子模块依赖（单向：replan/conflict → build）
from app.services.itinerary.build import (  # noqa: F401
    _candidates_for_ids,
    _coords_of,
    _poi_block_reason,
    _today_iso,
    build_matrix,
    build_payload,
    enrich_plan,
    generate_itinerary,
    rail_minutes_map,
    run_validate,
    solve_payload,
)
from app.solver.model import to_min
from app.solver.params import PARAMS

# add_poi 时段偏好（前端「上午 / 中午 / 晚上」）→ 允许「到达 + 游玩」整体落进的
# 时间窗（分钟，to_min 口径）。语义与 entry_cutoff 一致：leave ≤ 窗口收盘。
SLOT_WINDOWS: dict[str, tuple[int, int]] = {
    "morning": (to_min("08:00"), to_min("12:00")),
    "noon": (to_min("11:00"), to_min("14:30")),
    "evening": (to_min("17:30"), to_min("21:00")),
}



def _apply_slot_window(candidates: list[ledger.Candidate], poi_id: int, slot: str) -> None:
    """把指定候选的可用时间窗收紧到用户选的时段内（就地修改 Window）。

    与餐厅营业时间的窗口取交集后，若整个「到达+游玩」都放不进该时段，
    抛 ValueError("SLOT_NO_FIT")，由路由层转业务错误——前端收到后可去掉
    时段限制重试（用户明确的时段放不下，比悄悄改期更诚实）。
    """
    if slot not in SLOT_WINDOWS:
        raise ValueError("INVALID_SLOT")
    cand = next((c for c in candidates if c.poi.id == poi_id), None)
    if cand is None:
        raise ValueError("POI_NOT_FOUND")
    slot_open, slot_close = SLOT_WINDOWS[slot]
    stay = int(cand.poi.stay_minutes or 60)
    new_open = max(cand.window.open, slot_open)
    new_cutoff = min(cand.window.entry_cutoff, slot_close)
    # entry_cutoff 口径 = 最晚离开时刻；到达上限 = cutoff - stay
    if new_open > new_cutoff - stay:
        raise ValueError("SLOT_NO_FIT")
    cand.window.open = new_open
    cand.window.close = min(cand.window.close, slot_close)
    cand.window.entry_cutoff = new_cutoff



def _day_poi_ids(days: list[dict], day_index: int) -> list[int]:
    """取某一天的站点 poi_id 列表（越界返回空）。"""
    if not (1 <= day_index <= len(days)):
        return []
    return [int(s["poi_id"]) for s in days[day_index - 1].get("stops", [])]



def _deepcopy_plan(plan: dict) -> dict:
    """plan 深拷贝（选项之间互不影响）。"""
    import copy

    return copy.deepcopy(plan or {})



def _plan_day_summary(plan: dict) -> list[dict]:
    """把 plan_json 压成喂给 LLM 的每日摘要（只留决策需要的字段）。"""
    out: list[dict] = []
    for day in plan.get("days", []):
        stops = [
            {"name": s.get("name_zh", ""), "category": s.get("category", ""),
             "arrive": s.get("arrive", ""), "leave": s.get("leave", "")}
            for s in day.get("stops", [])
        ]
        out.append({
            "day_index": day.get("day_index"),
            "date": day.get("date", ""),
            "locked_day": bool(day.get("locked_day")),
            "stops": stops,
        })
    return out



def _solve_one_day_with_add(
    db: Session,
    itinerary: Itinerary,
    change: dict,
    day_index: int,
    before: dict,
    slots: SlotsIn,
    ctype: str,
    poi_ids: list[int],
    target_pid: int,
    candidates: list[ledger.Candidate],
) -> dict:
    """在指定 day_index 上尝试一次结构变更求解。成功返回 {"plan","before","report"}，失败返回 {"error"}。

    从 `replan_structural` 抽出，供「换天重试」循环复用——单日逻辑不变，只是把
    day_index 变成参数，避免重复代码。
    """
    import copy as _copy

    days = before.get("days", [])
    if not (1 <= day_index <= len(days)):
        return {"error": "INVALID_DAY"}
    day = days[day_index - 1]

    coords = _coords_of(candidates, slots.origin)
    matrix = build_matrix(db, coords, [c.poi.id for c in candidates])
    # 用户显式要求的点必须真的排进去：把目标点临时加进 must_visit（仅本次求解），
    # 否则它只是个普通候选，放不下时会被 disjunction 静默丢弃——
    # 表现为"重排成功但点没出现"，正是"手动添加途径点没有重新规划"的根因之一。
    # 放不下时 _global_check 报 locked_pois_missing → 上层返回 NO_FIT，如实告知用户。
    target_pid = int(change.get("replacement_poi_id") or change.get("poi_id") or 0)
    solve_slots = slots
    if ctype in {"add_poi", "swap_poi"} and target_pid:
        solve_slots = slots.model_copy(update={
            "must_visit": sorted({*(slots.must_visit or []), target_pid})
        })
    payload = build_payload(solve_slots, candidates, matrix, rail_minutes=rail_minutes_map(db))
    payload["request"]["days"] = 1
    payload["request"]["start_date"] = day.get("date") or _today_iso()
    payload["request"]["start_time"] = day.get("start_time") or slots.start_time
    # 用户显式要求放宽单日景点上限（NO_FIT 后的重试）：cap + 2 再试，
    # 步行/时间窗约束仍然生效——放得下才排，不是无脑塞。
    if change.get("relax_poi_cap"):
        cap = PARAMS.poi_cap.get(slots.rhythm, 5)
        payload["request"]["poi_cap_override"] = cap + 2
    # 用户显式要求放宽单日景点上限（NO_FIT 后的重试）：按 intensive 口径
    # （单日上限 8、步行 240）求解与校验。为什么必须连体力口径一起放宽：
    # relaxed 的步行上限 120 会在第 6 个点（6×25=150 分钟站内步行）把请求
    # 照样拒掉——只放宽景点数，功能等于无效（实测推演）。
    # 时间窗仍生效：放得下才排，不是无脑塞。
    validate_slots = slots
    if change.get("relax_poi_cap"):
        solve_slots = solve_slots.model_copy(update={"rhythm": "intensive"})
        payload["request"]["poi_cap_override"] = max(
            PARAMS.poi_cap["intensive"], (PARAMS.poi_cap.get(slots.rhythm, 5) + 2))
        validate_slots = solve_slots
    result = solve_payload(payload)
    if not result.get("feasible"):
        return {"error": "NO_FIT"}

    # 单日求解结果拼回原计划：保留原 day_index/date，其余天冻结
    new_day = result["plan"]["days"][0]
    # 一致性守卫：求解器会把放不下的点当普通候选静默丢弃。
    #
    # 语义：`add_poi` 是"在保留全部既有站点的前提下插入"。既有站点被挤掉
    # 说明这一天确实满了 → NO_FIT，由前端走 `relax_poi_cap` 重试或换天。
    # **不要**在这里静默接受丢站：那会让「加了新点、悄悄少两个旧点」成为默认行为，
    # 用户看到的是行程缩水却不知道为什么（`test_replan_relax_e2e` 明确锁这个契约）。
    #
    # 例外：`allow_drop_existing`（换天重试时由上层显式传入）——
    # 换天场景下用户只关心"这站能不能加进去"，允许放弃当天的次要站点，
    # 但必须把丢弃清单如实回传，前端提示"为了放下 X，第 N 天放弃了 Y"。
    kept = {int(s["poi_id"]) for s in new_day.get("stops", [])}
    if int(target_pid) not in kept:
        return {"error": "NO_FIT"}
    lost = [pid for pid in poi_ids if pid != int(target_pid) and pid not in kept]
    dropped_existing = [
        next((c.poi.name_zh for c in candidates if c.poi.id == pid), f"poi_{pid}")
        for pid in lost
    ]
    if lost and not change.get("allow_drop_existing"):
        return {"error": "NO_FIT", "dropped_existing": dropped_existing}
    new_day["day_index"] = day_index
    new_day["date"] = day.get("date") or _today_iso()
    new_day["start_time"] = day.get("start_time") or slots.start_time
    new_plan = _copy.deepcopy(before)
    new_plan["days"][day_index - 1] = new_day

    enriched = enrich_plan(db, new_plan, candidates, slots, slots.locale)
    report = run_validate(enriched, validate_slots, db)
    if report["errors"]:
        # 把校验失败的具体原因带回给调用方：INFEASIBLE 只有一个词，用户不知道
        # 为什么不行（实测：加途径点把原有站点挤到营业时间外，用户只看到失败）。
        # details 里的 errors 由路由层转成 ApiError details，前端可逐条展示。
        return {"error": "INFEASIBLE", "errors": report["errors"]}
    return {"plan": enriched, "before": before, "report": report,
            "dropped_existing": dropped_existing}



def clear_candidate_cache() -> None:
    """保留接口兼容；候选每次按需查询，避免陈旧缓存。"""
    return None



def replan_structural(db: Session, itinerary: Itinerary, change: dict, day_index: int) -> dict:
    """结构变更（add/remove/swap）局部重排：只重解受影响天，冻结天不动（§8.6）。

    返回 `{"plan", "before", "report}` 或 `{"error": code}`。
    """
    import copy as _copy

    before = _copy.deepcopy(itinerary.plan_json)
    days = before.get("days", [])
    if not (1 <= day_index <= len(days)):
        return {"error": "INVALID_DAY"}

    slots = SlotsIn(**itinerary.request_json)
    day = days[day_index - 1]
    poi_ids = [int(s["poi_id"]) for s in day.get("stops", [])]
    ctype = change["type"]

    if ctype == "add_poi":
        pid = change.get("poi_id")
        if pid is None:
            return {"error": "POI_NOT_FOUND"}
        poi = db.get(Poi, int(pid))
        if poi is None:
            return {"error": "POI_NOT_FOUND"}
        reason = _poi_block_reason(db, poi, slots.opt_in)
        if reason:
            return {"error": reason}
        if any(s.get("poi_id") == int(pid) for d in days for s in d.get("stops", [])):
            return {"error": "POI_EXISTS"}
        poi_ids.append(int(pid))
    elif ctype == "remove_poi":
        pid = change.get("poi_id")
        if pid is None or int(pid) not in poi_ids:
            return {"error": "STOP_NOT_FOUND"}
        poi_ids = [x for x in poi_ids if x != int(pid)]
    elif ctype == "swap_poi":
        old = change.get("poi_id")
        new = change.get("replacement_poi_id")
        if old is None or new is None:
            return {"error": "SWAP_POI_NOT_FOUND"}
        if int(old) not in poi_ids:
            return {"error": "STOP_NOT_FOUND"}
        rep = db.get(Poi, int(new))
        if rep is None:
            return {"error": "SWAP_POI_NOT_FOUND"}
        reason = _poi_block_reason(db, rep, slots.opt_in)
        if reason:
            return {"error": reason}
        if any(s.get("poi_id") == int(new) for d in days for s in d.get("stops", [])):
            return {"error": "POI_EXISTS"}
        poi_ids = [int(new) if x == int(old) else x for x in poi_ids]
    elif ctype == "change_days":
        # 改天数：这是**重排整份行程**，不是单日结构变更。
        # 走 generate_itinerary 的同一套求解（复用算法，不重写），
        # 但 persist=False —— 由调用方在用户确认后决定是否落库。
        new_days = change.get("days")
        try:
            days_int = int(new_days)
        except (TypeError, ValueError):
            return {"error": "INVALID_CHANGE_TYPE"}
        if not (1 <= days_int <= 5):
            return {"error": "INVALID_CHANGE_TYPE"}
        new_slots = slots.model_copy(update={"days": days_int})
        _it, detail = generate_itinerary(
            db, new_slots, slots.locale,
            owner={"user_id": itinerary.user_id, "guest_id": itinerary.guest_id},
            conversation_id=itinerary.conversation_id, persist=False,
        )
        if _it is None or not (detail or {}).get("plan"):
            return {"error": "NO_FIT"}
        return {"plan": detail["plan"], "before": before, "report": detail.get("validator_report")}
    else:
        return {"error": "INVALID_CHANGE_TYPE"}

    candidates = _candidates_for_ids(db, slots, set(poi_ids))
    if not candidates:
        return {"error": "NO_FIT"}

    # 目标点位 id：add_poi 用 poi_id，swap_poi 用 replacement_poi_id。
    # 必须在 slot 分支**外面**定义——换天重试循环也要用它（之前只在 `if slot:`
    # 里赋值，导致换天循环引用时 UnboundLocalError，整个 replan 500）。
    target_pid = int(change.get("replacement_poi_id") or change.get("poi_id") or 0)

    # 时段偏好（上午/中午/晚上）：收紧新增点位的可用窗口后再求解。
    # 只作用于真正被换上的那个点（add_poi 的 poi_id / swap_poi 的 replacement）。
    slot = change.get("slot")
    if slot:
        try:
            _apply_slot_window(candidates, target_pid, str(slot))
        except ValueError as exc:
            return {"error": str(exc)}

    # ---- add_poi 的「换天重试」（**必须显式开启**）----
    # 背景：用户在放置对话框里选的 day 是意图，不一定是硬约束——Day1 满了但
    # Day2 有空档时，用户真正想要的是"这站加进去"，而不是"必须在 Day1"。
    #
    # 但**默认不换天**：`test_replan_relax_e2e` 明确锁定「满员的一天不换天、
    # 直接 NO_FIT，由前端走 relax_poi_cap 重试」这条契约。擅自换天会让
    # 「加到第 1 天」变成「悄悄加到第 2 天」，用户不知道行程被改了哪一天。
    #
    # 所以：只有请求显式带 `allow_day_fallback=true` 才遍历其余天。
    # 前端在收到 NO_FIT 后，可以提示用户「第 1 天满了，要加到第 2 天吗？」，
    # 用户确认后再带这个标记重试。返回结果带 `placed_day_index` 供如实回显。
    tried: list[int] = []
    if change.get("allow_day_fallback"):
        order = [day_index] + [i for i in range(1, len(days) + 1) if i != day_index]
    else:
        order = [day_index]
    for idx, try_day in enumerate(order):
        if try_day < 1 or try_day > len(days):
            continue
        tried.append(try_day)
        # **关键**：每一天的站点集不同，候选集必须按目标天重建。
        # 之前这里复用按 day_index 算出的 poi_ids / candidates，换到第 2 天时
        # 用的还是第 1 天的站点，第 2 天原有站点根本没进候选——换天必然失败。
        day_ids = _day_poi_ids(days, try_day)
        if ctype == "add_poi":
            day_ids = day_ids + [int(change["poi_id"])]
        elif ctype == "swap_poi":
            old_pid = int(change["poi_id"])
            day_ids = [int(change["replacement_poi_id"]) if x == old_pid else x for x in day_ids]
        day_cands = _candidates_for_ids(db, slots, set(day_ids))
        if not day_cands:
            continue
        # 第一个尝试（用户选的那天）保持严格契约：丢站即 NO_FIT。
        # 后续换天尝试允许丢弃该天的次要站点——用户的核心诉求是"这站要加进去"，
        # 而不是"每天都必须一站不少"。丢弃清单会随结果回传，前端如实提示。
        attempt_change = change if idx == 0 else {**change, "allow_drop_existing": True}
        attempt = _solve_one_day_with_add(
            db, itinerary, attempt_change, try_day, before, slots, ctype, day_ids, target_pid,
            day_cands,
        )
        if "error" not in attempt:
            # 命中：把实际落位天号带回，前端可以如实提示"加到了第 N 天"
            attempt["placed_day_index"] = try_day
            attempt["tried_days"] = tried
            return attempt
        # 只在最后一天失败时才把原因带出去，避免把中间天的噪声当结论
        if idx == len(order) - 1:
            out = dict(attempt)
            out["tried_days"] = tried
            return out

    return {"error": "NO_FIT", "tried_days": tried}

