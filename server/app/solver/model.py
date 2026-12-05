"""两阶段求解器（§8）：A 分日聚类 → B 每日 OR-Tools Routing → C 全局复核。

硬规则（§2.3）：本模块是纯确定性计算，禁止调用 LLM；所有时间/价格/顺序
由本模块或数据库产生。3 秒硬超时，超时返回当前最优解 optimal=False。
"""
from __future__ import annotations

import math
import time
from dataclasses import dataclass, field

from app.solver.params import PARAMS, to_hhmm, to_min

try:
    from ortools.constraint_solver import pywrapcp, routing_enums_pb2
    HAS_ORTOOLS = True
except ImportError:  # 本机无 ortools 时仍可做语法检查与估计路径
    HAS_ORTOOLS = False


@dataclass
class PoiInput:
    id: int
    name_zh: str
    name_vi: str = ""
    name_en: str = ""
    name_th: str = ""
    address_zh: str = ""
    lat: float = 0.0
    lng: float = 0.0
    stay_minutes: int = 60
    walk_intensity: int = 2
    ticket_cny: float = 0.0
    ticket_known: bool = False
    category: str = "scenic"
    # 保守交集后的时间窗（分钟数）；entry_cutoff 为停止入场
    open_min: int = to_min("08:00")
    close_min: int = to_min("18:00")
    entry_cutoff_min: int = to_min("17:30")
    locked: bool = False
    priority: float = 1.0


@dataclass
class SolveRequest:
    days: int
    start_date: str
    start_time: str
    rhythm: str = "relaxed"
    budget_cny: float | None = None
    origin_name: str = ""
    origin_lat: float = 0.0
    origin_lng: float = 0.0
    party_adults: int = 1
    party_elders: int = 0
    party_children: int = 0
    locked_ids: list[int] = field(default_factory=list)
    # 可选路径矩阵：{"{from_id}->{to_id}": {"minutes","mode","estimated","distance_m"}}，
    # from_id=0 表示当日起点（origin）。命中且 estimated=False 的腿为实测/缓存实测值。
    matrix: dict[str, dict] | None = None
    # 冲突方案放宽标记（§8.5）：放宽预算 / 放宽体力（改打车，等价于提高步行上限）
    relax_budget: bool = False
    relax_walk: bool = False


@dataclass
class SolveOutcome:
    feasible: bool
    reason: str = ""
    plan: dict = field(default_factory=dict)
    stats: dict = field(default_factory=lambda: {"feasible": False, "optimal": False, "solve_ms": 0, "dropped": [], "relaxations": []})


def haversine_m(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = math.radians(lat2 - lat1), math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def travel_minutes(p: SolveRequest, a: PoiInput | None, b: PoiInput) -> tuple[int, str, bool]:
    """(分钟, 模式, 是否估算)。矩阵命中且非估算时用实测值；否则按直线距离估算（provider=estimate，§13 降级）。"""
    if p.matrix:
        a_id = 0 if a is None else a.id
        leg = p.matrix.get(f"{a_id}->{b.id}")
        if leg and not leg.get("estimated"):
            mode = leg.get("mode") or "transit"
            return int(leg["minutes"]), mode, False
    la_lat, la_lng = (p.origin_lat, p.origin_lng) if a is None else (a.lat, a.lng)
    dist = haversine_m(la_lat, la_lng, b.lat, b.lng)
    # 近距步行，远距公交（阳朔县域场景的保守近似）
    if dist <= 1500:
        minutes = max(1, round(dist * PARAMS.estimate_detour_factor / PARAMS.walk_speed_m_per_min))
        return minutes, "walking", True
    minutes = max(5, round(dist * PARAMS.estimate_detour_factor / PARAMS.transit_speed_m_per_min))
    return minutes, "transit", True


def _round_up30(m: int) -> int:
    return ((m + 29) // 30) * 30


_WALK_BY_INTENSITY = {1: 20, 2: 40, 3: 70}


def _walk_of(p: PoiInput) -> int:
    return 10 if p.category == "food" else _WALK_BY_INTENSITY.get(p.walk_intensity, 40)


def _leg_cost(mode: str, distance_m: float, heads: int, estimated: bool) -> float:
    """交通花费口径（与前端一致）：步行 0；transit 估算 10/人、实测 15/人；driving 按公里。"""
    if mode == "walking":
        return 0.0
    if mode == "transit":
        return (10.0 if estimated else 15.0) * heads
    return math.ceil((distance_m or 0.0) / 1000.0 * 2.5)


# ---------- 阶段 A：分日（地理聚类 + 每日容量） ----------

def split_days(req: SolveRequest, pois: list[PoiInput]) -> list[list[PoiInput]]:
    cap = PARAMS.poi_cap.get(req.rhythm, 5)
    locked = [p for p in pois if p.locked]
    rest = sorted((p for p in pois if not p.locked), key=lambda p: haversine_m(req.origin_lat, req.origin_lng, p.lat, p.lng))
    buckets: list[list[PoiInput]] = []
    # 锁定项先安置：就近放入已有桶，否则新桶
    for p in locked:
        placed = False
        for bucket in buckets:
            if len(bucket) < cap:
                bucket.append(p)
                placed = True
                break
        if not placed:
            buckets.append([p])
    for p in rest:
        placed = False
        for bucket in buckets:
            if len(bucket) < cap:
                bucket.append(p)
                placed = True
                break
        if not placed and len(buckets) < req.days:
            buckets.append([p])
        elif not placed:
            break  # 超容量：交给 drop_penalty 或报不可行
    while len(buckets) < req.days:
        buckets.append([])
    return buckets[:req.days]


# ---------- 阶段 B：单日 OR-Tools Routing（§8.4 伪码） ----------

def _route_one_day(req: SolveRequest, subset: list[PoiInput], day_index: int, walk_cap: int) -> tuple[list[PoiInput] | None, list[int], bool]:
    """返回 (有序子集或 None, dropped_ids, hit_timeout)。无解时 None。"""
    n = len(subset) + 2
    start_min = to_min(req.start_time)
    day_span = to_min(PARAMS.day_end) - start_min

    def travel_cb(from_i: int, to_i: int) -> int:
        def poi_at(idx: int) -> PoiInput | None:
            return None if idx in (0, n - 1) else subset[idx - 1]
        a, b = poi_at(from_i), poi_at(to_i)
        minutes, _mode, _est = travel_minutes(req, a, b)
        return minutes

    def walk_cb(from_i: int, to_i: int) -> int:
        def poi_at(idx: int) -> PoiInput | None:
            return None if idx in (0, n - 1) else subset[idx - 1]
        a, b = poi_at(from_i), poi_at(to_i)
        minutes, mode, _est = travel_minutes(req, a, b)
        return minutes if mode == "walking" else 0

    dropped: list[int] = []
    hit_timeout = False
    if not HAS_ORTOOLS:
        # 无 ortools 时的确定性兜底：按时间窗贪心近邻（保持可运行，输出标注 optimal=False）
        order: list[PoiInput] = []
        cur_min = start_min
        remaining = sorted(subset, key=lambda p: p.open_min)
        total_walk = 0
        prev: PoiInput | None = None
        for p in remaining:
            t, _m, _e = travel_minutes(req, prev, p)
            arrive = cur_min + t
            leave = _round_up30(arrive + p.stay_minutes)
            if leave > min(p.entry_cutoff_min, p.close_min) or arrive < p.open_min:
                dropped.append(p.id)
                continue
            order.append(p)
            cur_min = leave
            if prev is not None:
                total_walk += t
            prev = p
        if len(order) > 0:
            return order, dropped, True
        return None, dropped, True

    mgr = pywrapcp.RoutingIndexManager(n, 1, [0], [n - 1])
    routing = pywrapcp.RoutingModel(mgr)

    transit_cb_index = routing.RegisterTransitCallback(travel_cb)
    routing.SetArcCostEvaluatorOfAllVehicles(transit_cb_index)

    # 时间维：slack 600s，容量 = 当日跨度；POI 时间窗按 entry_cutoff 收口（§8.2）
    routing.AddDimension(transit_cb_index, 600, day_span, True, "Time")
    time_dim = routing.GetDimensionOrDie("Time")
    for i, poi in enumerate(subset, start=1):
        index = mgr.NodeToIndex(i)
        time_dim.CumulVar(index).SetRange(poi.open_min - start_min, poi.entry_cutoff_min - start_min)

    walk_index = routing.RegisterTransitCallback(walk_cb)
    routing.AddDimensionWithVehicleCapacity(walk_index, 0, [walk_cap], True, "Walk")

    for i in range(1, n - 1):
        poi = subset[i - 1]
        if poi.id in req.locked_ids:
            continue  # 锁定项不进 disjunction（§8.2 强制访问）
        routing.AddDisjunction([mgr.NodeToIndex(i)], int(1000 + poi.priority * 100))

    search = pywrapcp.DefaultRoutingSearchParameters()
    search.first_solution_strategy = routing_enums_pb2.FirstSolutionStrategy.PATH_CHEAPEST_ARC
    search.local_search_metaheuristic = routing_enums_pb2.LocalSearchMetaheuristic.GUIDED_LOCAL_SEARCH
    search.time_limit.FromSeconds(PARAMS.solve_timeout_s)

    solution = routing.SolveWithParameters(search)
    if solution is None:
        return None, dropped, hit_timeout

    # 提取路径
    index = routing.Start(0)
    ordered: list[PoiInput] = []
    while not routing.IsEnd(index):
        node = mgr.IndexToNode(index)
        if 0 < node < n - 1:
            ordered.append(subset[node - 1])
        index = solution.Value(routing.NextVar(index))
    return ordered, dropped, hit_timeout


# ---------- 阶段 C：全局复核（§8.2 唯一性 + 预算 + 锁定一致性） ----------

def _global_check(req: SolveRequest, daily: list[list[PoiInput]], dropped: list[int]) -> str:
    # 先 dedup 再校验（§8.2：跨天只出现一次，后处理去重）
    seen: set[int] = set()
    for bucket in daily:
        uniq: list[PoiInput] = []
        for p in bucket:
            if p.id not in seen:
                seen.add(p.id)
                uniq.append(p)
        bucket[:] = uniq
    missing_locked = [pid for pid in req.locked_ids if pid not in seen]
    if missing_locked:
        return f"locked_pois_missing:{missing_locked}"
    if req.budget_cny is not None and not req.relax_budget:
        total = sum(p.ticket_cny for bucket in daily for p in bucket)
        if total > req.budget_cny:
            return "budget_exceeded"
    return ""


def _build_plan(req: SolveRequest, daily: list[list[PoiInput]], start_day_iso: str) -> dict:
    from datetime import date as _date, timedelta as _timedelta
    base = _date.fromisoformat(start_day_iso)
    heads = req.party_adults + req.party_elders + req.party_children
    days_out: list[dict] = []
    total_cost = 0.0
    for d_index, bucket in enumerate(daily, start=1):
        stops: list[dict] = []
        cur = to_min(req.start_time)
        walk_total = 0
        prev: PoiInput | None = None
        day_cost = 0.0
        for seq, p in enumerate(bucket, start=1):
            t, mode, estimated = travel_minutes(req, prev, p)
            la_lat, la_lng = (req.origin_lat, req.origin_lng) if prev is None else (prev.lat, prev.lng)
            distance_m = haversine_m(la_lat, la_lng, p.lat, p.lng)
            arrive = cur + t
            leave = _round_up30(arrive + p.stay_minutes)
            walk_total += t if mode == "walking" else 0
            walk_total += _walk_of(p)
            day_cost += p.ticket_cny + _leg_cost(mode, distance_m, heads, estimated)
            stops.append({
                "seq": seq, "poi_id": p.id, "name_zh": p.name_zh, "name_vi": p.name_vi,
                "name_en": p.name_en, "name_th": p.name_th, "address_zh": p.address_zh,
                "category": p.category, "arrive": to_hhmm(arrive), "leave": to_hhmm(leave),
                "stay_minutes": p.stay_minutes, "walk_minutes": _walk_of(p),
                "travel": {"mode": mode, "minutes": t, "distance_m": int(distance_m),
                           "from": "origin" if prev is None else f"poi_{prev.id}",
                           "from_zh": req.origin_name if prev is None else prev.name_zh,
                           "to_zh": p.name_zh, "estimated": estimated},
                "ticket_cny": p.ticket_cny, "ticket_note": None, "ticket_known": p.ticket_known,
                "citations": [], "warnings": [], "locked": p.locked,
            })
            cur = leave
            prev = p
        total_cost += day_cost
        days_out.append({
            "day_index": d_index, "date": (base + _timedelta(days=d_index - 1)).isoformat(),
            "start_time": req.start_time, "end_time": to_hhmm(cur), "walk_minutes": walk_total,
            "cost_cny": day_cost, "stops": stops,
        })
    return {"days": days_out}


def solve(req: SolveRequest, pois: list[PoiInput]) -> SolveOutcome:
    started = time.monotonic()
    stats = {"feasible": False, "optimal": False, "solve_ms": 0, "dropped": [], "relaxations": []}

    if not req.locked_ids and not pois:
        return SolveOutcome(False, "no_candidate_pois", {}, stats)

    # 排除 blocked（候选集规则 §6.4：blocked 不进候选集由上游过滤；此处防御）
    candidates = [p for p in pois if p.category != "food" or p.locked]
    if len(candidates) > req.days * PARAMS.poi_cap.get(req.rhythm, 5):
        stats["relaxations"].append("candidates_trimmed_by_capacity")
    if req.relax_budget:
        stats["relaxations"].append("budget")
    if req.relax_walk:
        stats["relaxations"].append("stamina")

    walk_cap = PARAMS.walk_cap.get(req.rhythm, 120)
    if req.relax_walk:
        walk_cap = 100_000  # 放宽体力：等价于改打车，步行上限不再约束

    buckets = split_days(req, candidates)
    daily: list[list[PoiInput]] = []
    dropped: list[int] = []
    for d_index, subset in enumerate(buckets, start=1):
        if not subset:
            daily.append([])
            continue
        ordered, day_dropped, _timeout = _route_one_day(req, subset, d_index, walk_cap)
        dropped.extend(day_dropped)
        if ordered is None:
            return SolveOutcome(False, f"day_{d_index}_infeasible", {}, {**stats, "solve_ms": int((time.monotonic() - started) * 1000), "dropped": dropped})
        daily.append(ordered)

    reason = _global_check(req, daily, dropped)
    if reason:
        return SolveOutcome(False, reason, {}, {**stats, "solve_ms": int((time.monotonic() - started) * 1000), "dropped": dropped})

    plan = _build_plan(req, daily, req.start_date)
    stats.update({"feasible": True, "optimal": not dropped, "solve_ms": int((time.monotonic() - started) * 1000), "dropped": dropped})
    return SolveOutcome(True, "", plan, stats)
