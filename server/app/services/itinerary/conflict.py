"""冲突方案：跨城日、求解不可行、智能插入建议。

- `cross_city_options`：跨城日给出 A/B 两案（住 A 还是住 B），不自动替用户选；
- `conflict_options`：求解不可行时列出放宽方案；
- `suggest_placements`：给定待加 POI，建议插到哪一天哪两个站之间。
"""



from __future__ import annotations

import logging

from sqlalchemy.orm import Session

from app.core.logging import log
from app.facts import ledger
from app.models import Itinerary, Poi
from app.schemas.slots import SlotsIn
from app.services.itinerary.build import (  # noqa: F401
    _solve_variant,  # noqa: F401
    enrich_plan,
    logger,
    run_validate,
)

# 跨子模块依赖：`_solve_variant` 属于生成链路（build），冲突方案要复用它。
# 跨子模块依赖（单向：replan/conflict → build）
from app.services.itinerary.replan import SLOT_WINDOWS  # noqa: F401

#: 判定"跨城日"的门槛：单程 ≥ 40km 或 ≥ 60 分钟（设计文档 §5.8）。
CROSS_CITY_MIN_KM = 40.0



CROSS_CITY_MIN_MINUTES = 60




def _pkg():
    """取包模块（延迟导入，避免 __init__ ↔ conflict 的循环依赖）。

    测试用 `monkeypatch.setattr(svc, "_solve_variant", ...)` 打桩，
    直接引用本模块导入的名字会让 patch 失效——必须通过包模块间接调用。
    """
    from app.services import itinerary as _m

    return _m

def _heuristic_placement(plan: dict, poi: Poi, forbidden_days: set[int]) -> dict:
    """LLM 不可用时的规则兜底：站点最少且未锁定的天；餐饮点优先排中午。

    简单但可用：不追求最优，只保证给出的建议是合法可执行的。
    """
    days = [d for d in plan.get("days", []) if d.get("day_index") not in forbidden_days]
    if not days:
        days = plan.get("days", [])
    if not days:
        return {"day_index": 1, "slot": "morning", "reason": ""}
    day = min(days, key=lambda d: len(d.get("stops", [])))
    slot = "noon" if poi.category == "food" else "morning"
    return {
        "day_index": int(day.get("day_index") or 1),
        "slot": slot,
        "reason": f"当天站点较少，{'正餐时段' if poi.category == 'food' else '上午精力充沛'}适合安排「{poi.name_zh}」",
    }



def conflict_options(
    db: Session,
    slots: SlotsIn,
    candidates: list[ledger.Candidate],
    coords: dict[int, tuple[float, float]],
    matrix: dict[str, dict],
    reason: str,
) -> list[dict]:
    """按 硬约束 > 体力 > 预算 > 兴趣 逐级放宽，产出两套方案（§8.5）。"""
    # 方案一"少看点"：逐级舍弃非锁定站点直到可行。
    # 下限：每天至少保留 1 站（整体至少 max(1, days) 站）。没有下限的话，预算极紧时
    # 会一路丢到 0 站，而 `_global_check` 不判空行程，于是得到一个 feasible=True 的
    # 空方案——用户点它只会拿到「0 站 + 已验证」。丢到下限仍不可行就不给这个方案。
    min_stops = max(1, slots.days)

    def _stop_total(outcome: dict) -> int:
        return sum(len(d.get("stops", [])) for d in (outcome.get("plan") or {}).get("days", []))

    drop_ids: list[int] = []
    less = _pkg()._solve_variant(db, slots, candidates, coords, matrix, drop_ids=set(drop_ids))
    for _ in range(6):
        if less.get("feasible"):
            break
        stops = [s for day in less.get("plan", {}).get("days", []) for s in day.get("stops", [])]
        victims = [s for s in stops if s.get("poi_id") not in (slots.must_visit or []) and s.get("poi_id") not in drop_ids]
        if not victims:
            break
        # 再丢一个就低于下限时停止：宁可不给"少看点"方案，也不给 0 站方案
        if _stop_total(less) - 1 < min_stops:
            break
        victim = max(victims, key=lambda s: (s.get("ticket_cny", 0), s.get("walk_minutes", 0)))
        drop_ids.append(victim["poi_id"])
        less = _pkg()._solve_variant(db, slots, candidates, coords, matrix, drop_ids=set(drop_ids))
    if not less.get("feasible"):
        less = _pkg()._solve_variant(db, slots, candidates, coords, matrix, relax_budget=True, relax_walk=True, drop_ids=set(drop_ids))

    # 方案二"多花钱"：放宽预算与体力（改打车），站点全保留
    more = _pkg()._solve_variant(db, slots, candidates, coords, matrix, relax_budget=True, relax_walk=True)

    def finalize(outcome: dict) -> dict:
        plan = _pkg().enrich_plan(db, outcome["plan"], candidates, slots, slots.locale)
        report = _pkg().run_validate(plan, slots, db)
        if report["errors"]:
            # 放宽后仍不过：不给用户有 errors 的方案（§8.5 规则）
            return {"feasible": False, "plan": plan, "report": report, "stats": outcome.get("stats", {})}
        return {"feasible": True, "plan": plan, "report": report, "stats": outcome.get("stats", {})}

    less_f = finalize(less)
    more_f = finalize(more)
    dropped_names = [c.poi.name_zh for c in candidates if c.poi.id in drop_ids]
    more_cost = sum(d.get("cost_cny", 0) for d in more_f["plan"].get("days", []))
    options: list[dict] = []
    if less_f["feasible"]:
        options.append({
            "key": "less", "title_key": "conflict.less.title",
            "desc_key": "conflict.less.budget" if reason == "budget_exceeded" else "conflict.less.walk",
            "stats": {"dropped": dropped_names, "relaxations": list(less_f["stats"].get("relaxations") or [])},
            "plan": less_f["plan"], "itinerary_id": None,
        })
    if more_f["feasible"]:
        options.append({
            "key": "more", "title_key": "conflict.more.title",
            "desc_key": "conflict.more.budget" if reason == "budget_exceeded" else "conflict.more.walk",
            "stats": {"extra_cost": (more_cost - (slots.budget_cny or 0)) if slots.budget_cny is not None else None,
                      "relaxations": list(more_f["stats"].get("relaxations") or [])},
            "plan": more_f["plan"], "itinerary_id": None,
        })
    if not options:
        # 两套放宽都不可行：返回一条**没有 plan** 的说明项，由上层提示"无可行方案"。
        # 关键：`plan` 必须是 None 而不是 {}。原先给 {}，用户点了这个选项后
        # fsm 会拿 {} 去 _pkg().run_validate({}) —— 空 plan 校验必然通过，
        # 于是创建一条 plan_json={} 的空行程（"报告生成失败"的根源之一）。
        options.append({
            "key": "less", "title_key": "conflict.none.title", "desc_key": "conflict.none.desc",
            "stats": {"relaxations": []}, "plan": None, "itinerary_id": None,
        })
    return options



def cross_city_options(
    plan: dict,
    slots: SlotsIn,
    *,
    candidates: list[ledger.Candidate] | None = None,
) -> list[dict]:
    """跨城日（当天跑到远城却没在那过夜）→ 给 A/B 两案让用户选。

    为什么不自动修复（2026-12-19 决策）：
    - 自动「住目的地」= 替用户改住宿，涉及钱与偏好，用户没授权；
    - 自动「删远端点」= 删掉用户明确想去的地方。
    两条路都是单方面改变用户意图。与项目一贯纪律一致：**只提示，让用户点**。

    方案（对齐设计文档 §5.8「跨城二选一」）：
    - **A 住目的地**：把该日终点设为目的地城市（住宿锚点切换），行程保留全部站点；
    - **B 换近点**：删掉跨城的远端站点，只玩出发城市周边的点。

    两个方案的 `plan` 都是**基于当前 plan 的确定性改写**，不是重新求解——
    避免与已有求解器/闭环逻辑打架。

    Args:
        plan: 已生成的行程。
        slots: 当前槽位（取 origin 城市做对比基准）。
        candidates: 候选池（B 案筛"同城近点"用；缺省时 B 案只删不补）。

    Returns:
        两案列表；不跨城时返回空列表。
    """
    # 延迟导入：打破 build ↔ conflict ↔ present 的循环依赖（见包 __init__ 说明）
    from app.validator.repair import _day_drive_minutes  # noqa: F401 - 保持导入一致

    origin_city = ""
    if slots.origin is not None:
        origin_city = (slots.origin.name_zh or slots.origin.name or "")
    # 出发地所在城市（复用既有推断：名称里含城市名）
    from app.agent.slot_policy import CITY_CHOICES

    origin_city_cn = ""
    for _code, cn in CITY_CHOICES:
        if cn[:2] and cn[:2] in origin_city:
            origin_city_cn = cn
            break

    # 找出跨城的站点：所在城市 != 出发城市
    far_stops: list[dict] = []
    for day in plan.get("days", []) or []:
        for stop in day.get("stops") or []:
            if stop.get("category") in ("meal", "food"):
                continue
            city = str(stop.get("city") or "")
            if city and origin_city_cn and city != origin_city_cn:
                far_stops.append(stop)
    if not far_stops:
        return []

    far_city = str(far_stops[0].get("city") or "")

    # ---- A 案：住目的地（保留全部站点，切换当日落脚点）----
    plan_a = _pkg()._deepcopy_plan(plan)
    for day in plan_a.get("days", []) or []:
        has_far = any(str(s.get("city") or "") == far_city
                      for s in (day.get("stops") or []))
        if has_far:
            day["day_end"] = f"{far_city}（当日落脚点）"
            day["transition"] = True
            day["loop"] = False

    # ---- B 案：删远端点，只玩出发城市 ----
    plan_b = _pkg()._deepcopy_plan(plan)
    dropped_names: list[str] = []
    for day in plan_b.get("days", []) or []:
        keep: list[dict] = []
        for stop in day.get("stops") or []:
            city = str(stop.get("city") or "")
            if city and origin_city_cn and city != origin_city_cn:
                dropped_names.append(str(stop.get("name_zh") or stop.get("poi_id") or ""))
                continue
            keep.append(stop)
        day["stops"] = keep
        for seq, s in enumerate(keep, start=1):
            s["seq"] = seq
        if keep:
            day["end_time"] = str(keep[-1].get("leave") or day.get("end_time") or "")

    return [
        {
            "key": "more",
            "title_key": "conflict.crossCity.stay.title",
            "desc_key": "conflict.crossCity.stay.desc",
            "stats": {"extra_cost": None, "relaxations": [],
                      "far_city": far_city, "nights_added": 1},
            "plan": plan_a, "itinerary_id": None,
        },
        {
            "key": "less",
            "title_key": "conflict.crossCity.near.title",
            "desc_key": "conflict.crossCity.near.desc",
            "stats": {"dropped": dropped_names, "relaxations": [],
                      "far_city": far_city},
            "plan": plan_b, "itinerary_id": None,
        },
    ]



async def suggest_placements(db: Session, itinerary: Itinerary, poi_ids: list[int]) -> dict:
    """为待添加的途经点给出「哪一天 + 上午/中午/晚上」的推荐。

    LLM 失败（未配 key / 熔断 / 超时 / 输出不可解析）逐点走规则兜底，
    保证端点永远返回可执行的 placements——前端以此作为对话框的默认选中项。
    """
    # 延迟导入：打破 build ↔ conflict ↔ present 的循环依赖（见包 __init__ 说明）
    plan = itinerary.plan_json or {}
    pois = db.query(Poi).filter(Poi.id.in_(poi_ids)).all()
    by_id = {p.id: p for p in pois}
    valid_days = {int(d.get("day_index") or i + 1) for i, d in enumerate(plan.get("days", []))}
    slots_dump = itinerary.request_json or {}

    suggestions: dict[int, dict] = {}
    source = "heuristic"
    if pois:
        day_summary = _pkg()._plan_day_summary(plan)
        prompt = (
            "你在为旅行行程安排新增途经点。根据现有行程的节奏（各天已有站点、到达/离开时刻），"
            "为每个候选点推荐最合适的一天（day_index）与时段（slot：morning/noon/evening，"
            "分别约 08:00-12:00 / 11:00-14:30 / 17:30-21:00）。"
            "餐饮类候选点放 noon 或 evening；locked_day=true 的天不要排。只输出 JSON。\n"
            f"现有行程：{day_summary}\n"
            f"行程目的地：{slots_dump.get('destination')}\n"
            f"候选点：{[{'poi_id': p.id, 'name': p.name_zh, 'category': p.category, 'stay_minutes': p.stay_minutes, 'city': p.city} for p in pois]}\n"
            '输出格式：{"placements":[{"poi_id":1,"day_index":1,"slot":"morning","reason":"一句话理由"}]}'
        )
        try:
            from app.llm.agent import complete

            text, _usage = await complete(
                [{"role": "user", "content": prompt}],
                json_mode=True,
                temperature=0.2,
                max_tokens=800,
            )
            # 剥掉可能的 ```json 围栏
            body = text.strip()
            if body.startswith("```"):
                body = body.strip("`")
                body = body[body.find("{"):body.rfind("}") + 1]
            import json as _json

            data = _json.loads(body)
            for item in data.get("placements", []):
                pid = int(item.get("poi_id") or 0)
                day = int(item.get("day_index") or 0)
                slot = str(item.get("slot") or "")
                if pid in by_id and day in valid_days and slot in SLOT_WINDOWS:
                    suggestions[pid] = {
                        "day_index": day,
                        "slot": slot,
                        "reason": str(item.get("reason") or ""),
                    }
            if suggestions:
                source = "llm"
        except Exception as exc:  # LLM 任何失败都降级，不阻断
            log(logger, logging.INFO, "suggest_placement_llm_failed", err=str(exc))

    placements: list[dict] = []
    forbidden: set[int] = set()
    for pid in poi_ids:
        poi = by_id.get(pid)
        if poi is None:
            continue
        rec = suggestions.get(pid) or _heuristic_placement(plan, poi, forbidden)
        rec = {"poi_id": pid, **rec}
        if rec.get("slot") == "noon" and poi.category == "food":
            # 兜底建议被采用后，同一天尽量不再重复占中午（保持简单：按建议顺序生效）
            forbidden.add(rec.get("day_index"))
        placements.append(rec)
    return {"placements": placements, "source": source}

