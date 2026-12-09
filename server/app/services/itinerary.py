"""行程生成服务：把槽位 → 候选 POI → 求解 → 校验 → 落库（设计文档 §2.2 / §8 / §9）。

铁律落地：
- 本模块不产出任何数字：时间/价格/顺序全部来自 solver 或 fact_records。
- 求解经进程池（并发=1，`lock:solve` 互斥）。锁被占用 → 429 RATE_LIMITED；
  池故障时 single 档位降级进程内直解、multi 档位直接报错（见 solve_payload）。
- 校验器独立重算，不复用求解器中间结果。
- 冲突时按 硬约束 > 体力 > 预算 > 兴趣 逐级放宽，产出两套方案（§8.5）。
"""
from __future__ import annotations

import logging
from dataclasses import asdict
from datetime import date
from typing import Any

from sqlalchemy.orm import Session

from app.core import clock
from app.core.config import get_settings
from app.core.errors import ApiError
from app.core.logging import log
from app.facts import ledger
from app.integrations import amap
from app.models import Itinerary, Poi
from app.schemas.slots import SlotsIn
from app.solver.model import PoiInput, SolveOutcome, SolveRequest, solve
from app.solver.pool import SolveBusy, solve_queued
from app.validator.checker import validate

logger = logging.getLogger("zhiyou.itinerary")


# ---------------- 基础 ----------------

def _today_iso() -> str:
    return clock.today_iso()


def default_title(slots: SlotsIn) -> str:
    o = (slots.origin.name_zh if slots.origin and slots.origin.name_zh else (slots.origin.name if slots.origin else "阳朔"))
    return f"{o}出发 · {slots.days} 天行程"


def status_from_report(report: dict) -> str:
    if report.get("errors"):
        return "failed"
    if report.get("unverified_segments"):
        return "unverified"
    if report.get("reference_based_stops"):
        return "reference_based"
    return "validated"


def _coords_of(candidates: list[ledger.Candidate], origin: SlotsIn.origin | None) -> dict[int, tuple[float, float]]:
    coords: dict[int, tuple[float, float]] = {}
    if origin is not None:
        coords[0] = (float(origin.lat), float(origin.lng))
    for c in candidates:
        coords[c.poi.id] = (float(c.poi.lat), float(c.poi.lng))
    return coords


def build_matrix(db: Session, coords: dict[int, tuple[float, float]], candidate_ids: list[int]) -> dict[str, dict]:
    """从 route_cache 构建求解矩阵；未命中缓存时按估算降级（§13）。

    注意：高德路径规划 HTTP **尚未接入**，当前所有腿都是 `estimate_leg` 的
    直线距离 ×1.4 估算，`estimated=True`——不是真实路网时长。
    """
    if not coords:
        return {}
    result = amap.get_route_matrix(db, candidate_ids, coords=coords, mode="driving")
    return {
        key: {"minutes": leg.minutes, "mode": leg.mode, "estimated": leg.estimated, "distance_m": leg.distance_m}
        for key, leg in result["legs"].items()
    }


def build_payload(
    slots: SlotsIn,
    candidates: list[ledger.Candidate],
    matrix: dict[str, dict],
    *,
    relax_budget: bool = False,
    relax_walk: bool = False,
    drop_ids: set[int] | None = None,
) -> dict[str, Any]:
    drop_ids = drop_ids or set()
    pois: list[dict] = []
    for c in candidates:
        if c.poi.id in drop_ids:
            continue
        p = c.poi
        pois.append({
            "id": p.id, "name_zh": p.name_zh, "name_vi": p.name_vi or "", "name_en": p.name_en or "",
            "name_th": "", "address_zh": p.address_zh or "",
            "lat": float(p.lat), "lng": float(p.lng),
            "stay_minutes": p.stay_minutes, "walk_intensity": p.walk_intensity,
            "ticket_cny": c.ticket.total, "ticket_known": c.ticket.known,
            "category": p.category,
            "open_min": c.window.open, "close_min": c.window.close, "entry_cutoff_min": c.window.entry_cutoff,
            "locked": p.id in (slots.must_visit or []),
            "priority": 1.0,
        })
    origin = slots.origin
    req = SolveRequest(
        days=slots.days,
        start_date=slots.start_date or _today_iso(),
        start_time=slots.start_time,
        rhythm=slots.rhythm,
        budget_cny=slots.budget_cny,
        origin_name=origin.name if origin else "",
        origin_lat=float(origin.lat) if origin else 0.0,
        origin_lng=float(origin.lng) if origin else 0.0,
        party_adults=slots.party.adults,
        party_elders=slots.party.elders,
        party_children=slots.party.children,
        locked_ids=list(slots.must_visit or []),
        matrix=matrix or None,
        relax_budget=relax_budget,
        relax_walk=relax_walk,
    )
    return {"request": asdict(req), "pois": pois}


def _solve_direct(payload: dict) -> dict:
    req = SolveRequest(**payload["request"])
    pois = [PoiInput(**p) for p in payload["pois"]]
    outcome: SolveOutcome = solve(req, pois)
    return {"feasible": outcome.feasible, "reason": outcome.reason, "plan": outcome.plan, "stats": outcome.stats}


def solve_payload(payload: dict) -> dict:
    """经进程池求解；池故障时按部署档位决定是否降级（§13）。

    - 锁被占用（`SolveBusy`）→ 抛 ApiError RATE_LIMITED（HTTP 429），
      不再返回 None 让上层静默直解——互斥/排队上限必须真实生效。
    - 其他池故障（超时/进程崩溃）：single 档位记录 warning 后降级进程内直解；
      multi 档位直接抛 INTERNAL，禁止多实例下静默直解打爆 CPU。
    """
    try:
        return solve_queued(payload)
    except SolveBusy:
        raise ApiError("RATE_LIMITED", "求解通道繁忙，请稍后重试") from None
    except Exception as exc:
        log(logger, logging.WARNING, "solve_pool_failed", err=str(exc))
        if get_settings().deployment_mode == "multi":
            raise ApiError("INTERNAL", "求解服务暂不可用，请稍后重试") from exc
        return _solve_direct(payload)


# ---------------- 计划后处理 ----------------

def _warnings_for_stop(c: ledger.Candidate, cited_facts: list, today: date) -> list[str]:
    warnings: list[str] = []
    if c.window.multi:
        warnings.append("MULTI_SOURCE")
    if c.window.grade == "reference":
        warnings.append("REFERENCE_WINDOW")
    if not c.ticket.known and c.poi.category not in ("food", "market"):
        warnings.append("TICKET_UNKNOWN")
    if c.ticket.note:
        warnings.append(c.ticket.note)
    for f in cited_facts:
        if f.valid_until and f.valid_until < today:
            warnings.append("FACT_EXPIRED")
    return list(dict.fromkeys(warnings))


def enrich_plan(
    db: Session,
    plan: dict,
    candidates: list[ledger.Candidate],
    slots: SlotsIn,
    locale: str,
) -> dict:
    """为每个 stop 挂出处引用与警告；为每天挂出发地（前端展示用，不参与求解）。"""
    by_id = {c.poi.id: c for c in candidates}
    facts_map = ledger.load_facts(db, poi_ids={c.poi.id for c in candidates})
    today = clock.today()
    origin = slots.origin

    for day in plan.get("days", []):
        if origin is not None:
            day["origin"] = {
                "name": origin.name, "address": origin.name_zh or origin.name, "kind": "origin",
                "located": True, "lat": float(origin.lat), "lng": float(origin.lng),
                "poi_id": origin.poi_id,
            }
        for stop in day.get("stops", []):
            c = by_id.get(stop["poi_id"])
            if c is None:
                continue
            facts = facts_map.get(c.poi.id, [])
            cited_ids = set(c.window.fact_ids) | set(c.ticket.fact_ids)
            cited_facts = [f for f in facts if f.id in cited_ids or f.category == "taboo"]
            stop["citations"] = ledger.citation_payload(db, cited_facts, locale)
            stop["warnings"] = _warnings_for_stop(c, cited_facts, today)
            if not c.ticket.known:
                stop["ticket_note"] = c.ticket.note
            stop["locked"] = c.poi.id in (slots.must_visit or [])
    return plan


def fact_ids_of(plan: dict) -> list[int]:
    ids: set[int] = set()
    for day in plan.get("days", []):
        for stop in day.get("stops", []):
            for cit in stop.get("citations", []):
                if cit.get("fact_id"):
                    ids.add(int(cit["fact_id"]))
    return sorted(ids)


def run_validate(plan: dict, slots: SlotsIn, db: Session) -> dict:
    party = {"adults": slots.party.adults, "elders": slots.party.elders, "children": slots.party.children}
    candidates = ledger.load_candidates(db, slots.opt_in, party)
    windows = {c.poi.id: {"open": c.window.open, "close": c.window.close, "entry_cutoff": c.window.entry_cutoff,
                          "grade": c.window.grade, "multi": c.window.multi, "fact_ids": c.window.fact_ids}
               for c in candidates}
    return validate(plan, slots.model_dump(), ledger.fact_index(db, set(fact_ids_of(plan))), windows)


def current_candidates(db: Session, slots: SlotsIn) -> list[ledger.Candidate]:
    party = {"adults": slots.party.adults, "elders": slots.party.elders, "children": slots.party.children}
    return ledger.load_candidates(db, slots.opt_in, party)


def clear_candidate_cache() -> None:
    """保留接口兼容；候选每次按需查询，避免陈旧缓存。"""
    return None


# ---------------- 生成 ----------------

def generate_itinerary(
    db: Session,
    slots: SlotsIn,
    locale: str,
    *,
    owner: dict[str, Any],
    conversation_id: int | None = None,
    title: str | None = None,
    persist: bool = True,
) -> tuple[Itinerary | None, dict]:
    """求解 + 校验 + 落库。返回 (itinerary, detail)；无解时返回冲突方案（§8.5）。"""
    if slots.origin is None:
        raise ApiError("VALIDATION_ERROR", "请先选择出发地（origin 无默认值）")

    candidates = current_candidates(db, slots)
    coords = _coords_of(candidates, slots.origin)
    matrix = build_matrix(db, coords, [c.poi.id for c in candidates])
    payload = build_payload(slots, candidates, matrix)
    result = solve_payload(payload)

    if not result.get("feasible"):
        options = conflict_options(db, slots, candidates, coords, matrix, result.get("reason", "infeasible"))
        detail = {
            "itinerary_id": None, "version": 1, "status": "failed", "locale": locale,
            "solver_stats": result.get("stats"), "validator_report": None, "plan": {},
            "conflict_options": options, "warnings": [],
        }
        return None, detail

    plan = enrich_plan(db, result["plan"], candidates, slots, locale)
    report = run_validate(plan, slots, db)
    status = status_from_report(report)
    if report["errors"]:
        # 校验不过：降级为"部分行程 + 说明"，仍返回给用户（§5.7）
        status = "failed"

    itinerary = Itinerary(
        user_id=owner.get("user_id"),
        guest_id=owner.get("guest_id"),
        conversation_id=conversation_id,
        locale=locale,
        title=title or default_title(slots),
        request_json=slots.model_dump(),
        plan_json=plan,
        status=status,
        solver_stats=result.get("stats"),
        validator_report=report,
        facts_snapshot=fact_ids_of(plan),
        # FIX-14：创建时不签发分享令牌（最小权限）。分享令牌只在
        # POST /itineraries/{id}/share 时由 security.new_share_token() 生成，
        # 与 share.py 的"所有者显式创建/换发、DELETE 撤销"语义一致。
        share_token=None,
        version=1,
    )
    if persist:
        db.add(itinerary)
        db.flush()
    return itinerary, to_detail(itinerary, conflict_options=[])


def to_detail(itinerary: Itinerary, conflict_options: list[dict] | None = None) -> dict:
    stats = itinerary.solver_stats or {}
    report = itinerary.validator_report or {}
    return {
        "itinerary_id": itinerary.id,
        "version": itinerary.version,
        "status": itinerary.status,
        "locale": itinerary.locale,
        "solver_stats": {
            "feasible": bool(stats.get("feasible", False)),
            "optimal": bool(stats.get("optimal", False)),
            "solve_ms": int(stats.get("solve_ms", 0)),
            "dropped": [str(x) for x in (stats.get("dropped") or [])],
            "relaxations": list(stats.get("relaxations") or []),
        },
        "validator_report": report,
        "plan": itinerary.plan_json,
        "conflict_options": conflict_options or [],
        "warnings": report.get("warnings", []),
    }


# ---------------- 局部重排（结构变更接真机求解器） ----------------

def _poi_block_reason(db: Session, poi: Poi, opt_in: list[str]) -> str | None:
    """返回阻塞原因码：'POI_BLOCKED'（事实全为 blocked）或 'NO_WINDOW'（无可用时间窗）。"""
    facts = ledger.load_facts(db, poi_ids={poi.id}).get(poi.id, [])
    hours = [f for f in facts if f.category == "hours" and f.status == "active"]
    if not hours:
        return "NO_WINDOW"
    if all(f.constraint_grade == "blocked" for f in hours):
        return "POI_BLOCKED"
    if ledger.poi_window(facts, poi.category, opt_in, poi.id) is None:
        return "NO_WINDOW"
    return None


def _candidates_for_ids(db: Session, slots: SlotsIn, poi_ids: set[int]) -> list[ledger.Candidate]:
    pois = db.query(Poi).filter(Poi.id.in_(poi_ids)).all()
    facts = ledger.load_facts(db, poi_ids=poi_ids)
    party = {"adults": slots.party.adults, "elders": slots.party.elders, "children": slots.party.children}
    out: list[ledger.Candidate] = []
    for p in pois:
        win = ledger.poi_window(facts.get(p.id, []), p.category, slots.opt_in, p.id)
        if win is None:
            continue
        out.append(ledger.Candidate(poi=p, window=win, ticket=ledger.ticket_for(facts.get(p.id, []), party)))
    return out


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
    else:
        return {"error": "INVALID_CHANGE_TYPE"}

    candidates = _candidates_for_ids(db, slots, set(poi_ids))
    if not candidates:
        return {"error": "NO_FIT"}

    coords = _coords_of(candidates, slots.origin)
    matrix = build_matrix(db, coords, [c.poi.id for c in candidates])
    payload = build_payload(slots, candidates, matrix)
    payload["request"]["days"] = 1
    payload["request"]["start_date"] = day.get("date") or _today_iso()
    payload["request"]["start_time"] = day.get("start_time") or slots.start_time
    result = solve_payload(payload)
    if not result.get("feasible"):
        return {"error": "NO_FIT"}

    # 单日求解结果拼回原计划：保留原 day_index/date，其余天冻结
    new_day = result["plan"]["days"][0]
    new_day["day_index"] = day_index
    new_day["date"] = day.get("date") or _today_iso()
    new_day["start_time"] = day.get("start_time") or slots.start_time
    new_plan = _copy.deepcopy(before)
    new_plan["days"][day_index - 1] = new_day

    enriched = enrich_plan(db, new_plan, candidates, slots, slots.locale)
    report = run_validate(enriched, slots, db)
    if report["errors"]:
        return {"error": "INFEASIBLE"}
    return {"plan": enriched, "before": before, "report": report}


# ---------------- 冲突两方案 ----------------

def _solve_variant(db, slots, candidates, coords, matrix, *, relax_budget=False, relax_walk=False, drop_ids=None) -> dict:
    payload = build_payload(slots, candidates, matrix, relax_budget=relax_budget, relax_walk=relax_walk, drop_ids=drop_ids)
    return solve_payload(payload)


def conflict_options(
    db: Session,
    slots: SlotsIn,
    candidates: list[ledger.Candidate],
    coords: dict[int, tuple[float, float]],
    matrix: dict[str, dict],
    reason: str,
) -> list[dict]:
    """按 硬约束 > 体力 > 预算 > 兴趣 逐级放宽，产出两套方案（§8.5）。"""
    # 方案一"少看点"：逐级舍弃非锁定站点直到可行
    drop_ids: list[int] = []
    less = _solve_variant(db, slots, candidates, coords, matrix, drop_ids=set(drop_ids))
    for _ in range(6):
        if less.get("feasible"):
            break
        stops = [s for day in less.get("plan", {}).get("days", []) for s in day.get("stops", [])]
        victims = [s for s in stops if s.get("poi_id") not in (slots.must_visit or []) and s.get("poi_id") not in drop_ids]
        if not victims:
            break
        victim = max(victims, key=lambda s: (s.get("ticket_cny", 0), s.get("walk_minutes", 0)))
        drop_ids.append(victim["poi_id"])
        less = _solve_variant(db, slots, candidates, coords, matrix, drop_ids=set(drop_ids))
    if not less.get("feasible"):
        less = _solve_variant(db, slots, candidates, coords, matrix, relax_budget=True, relax_walk=True, drop_ids=set(drop_ids))

    # 方案二"多花钱"：放宽预算与体力（改打车），站点全保留
    more = _solve_variant(db, slots, candidates, coords, matrix, relax_budget=True, relax_walk=True)

    def finalize(outcome: dict) -> dict:
        plan = enrich_plan(db, outcome["plan"], candidates, slots, slots.locale)
        report = run_validate(plan, slots, db)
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
        # 两套都不可行：返回带 reason 的空方案，由上层提示（不硬排）
        options.append({
            "key": "less", "title_key": "conflict.none.title", "desc_key": "conflict.none.desc",
            "stats": {"relaxations": []}, "plan": {}, "itinerary_id": None,
        })
    return options
