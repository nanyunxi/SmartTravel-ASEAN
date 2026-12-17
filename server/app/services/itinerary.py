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
from app.schemas.slots import OriginIn, SlotsIn
from app.solver.model import PoiInput, SolveOutcome, SolveRequest, solve, to_min
from app.solver.params import PARAMS
from app.solver.pool import SolveBusy, solve_queued
from app.validator.checker import validate

logger = logging.getLogger("zhiyou.itinerary")


# ---------------- 基础 ----------------

def _today_iso() -> str:
    return clock.today_iso()


def default_title(slots: SlotsIn) -> str:
    o = (slots.origin.name_zh if slots.origin and slots.origin.name_zh else (slots.origin.name if slots.origin else "阳朔"))
    return f"{o}出发 · {slots.days} 天行程"


def drop_unfilled_days(plan: dict, requested_days: int | None) -> bool:
    """C1：候选池不足时「体面地少」，去掉**尾部**空天而不是整份标 failed。

    用户请求 3 天、池子只够排 2 天时，旧行为是输出一个空天 → 校验器
    EMPTY_DAY → status=failed → 用户看到「校验未通过」，既吓人又没告诉原因。
    新行为：只输出排得满的天，并记录 days_requested / days_filled，
    由编排层发警告、前端给出「可减少天数或补充景点」的解释。

    边界：
    - 只裁**尾部**空天（池子耗尽的典型形态）；中段空天说明是排程问题，
      如实交给校验器报错，不做静默美化；
    - 全部天都空（一个站点都没有）不降级——那是 EMPTY_PLAN，必须失败；
    - 返回 True = 发生了实际降级（filled < 用户请求的天数）。
    """
    days = plan.get("days") or []
    trimmed = list(days)
    while trimmed and not (trimmed[-1].get("stops") or []):
        trimmed.pop()
    if not trimmed or len(trimmed) == len(days):
        return False
    plan["days"] = trimmed
    plan["days_requested"] = max(int(requested_days or len(days)), len(days))
    plan["days_filled"] = len(trimmed)
    return len(trimmed) < plan["days_requested"]


def status_from_report(report: dict) -> str:
    """校验报告 → 行程状态。

    `stop_count`（校验器新增）= 0 时一律 `failed`：没有任何站点就不存在"时段"，
    此前各项检查零次执行会真空通过，0 站行程因此被标成 `validated`（信任层假阳性）。
    缺 `stop_count` 的老报告按原口径处理（不猜），避免历史数据被误判。
    """
    if report.get("errors"):
        return "failed"
    if report.get("stop_count") == 0:
        return "failed"
    if report.get("unverified_segments"):
        return "unverified"
    if report.get("reference_based_stops"):
        return "reference_based"
    return "validated"


def _coords_of(candidates: list[ledger.Candidate], origin: OriginIn | None) -> dict[int, tuple[float, float]]:
    """构造 poi_id -> (lng, lat) 的坐标表，供 amap 层直接拼 `lng,lat` 请求。

    **顺序必须是 (lng, lat)**，不是 (lat, lng)：
    - 高德 REST API 的 `origin`/`destination` 参数格式是 `经度,纬度`；
    - `amap.fetch_driving_leg` 按 `origin[0]=lng, origin[1]=lat` 拼串；
    - `amap.estimate_leg` 内部转成 `haversine_m(lat, lng, ...)`。

    历史缺陷（实测）：这里原先返回 (lat, lng)，与 amap 层的 (lng, lat) 约定相反，
    导致所有实测路径把桂林（25.27, 110.29）当成（110.29, 25.27）——太平洋上的点。
    算出的距离是几千公里，转成分钟数后任何点都排不进当天时间窗，
    表现为「添加途径点没有可插入时段」(NO_FIT)。**这是 NO_FIT 的真因，
    不是求解器窗口约束问题**——之前多次只改求解器窗口都没修好，就是因为没动这里。
    """
    coords: dict[int, tuple[float, float]] = {}
    if origin is not None:
        coords[0] = (float(origin.lng), float(origin.lat))
    for c in candidates:
        coords[c.poi.id] = (float(c.poi.lng), float(c.poi.lat))
    return coords


def build_matrix(
    db: Session,
    coords: dict[int, tuple[float, float]],
    candidate_ids: list[int],
    *,
    real: bool = True,
) -> dict[str, dict]:
    """从 route_cache 构建求解矩阵。

    `real=True`（默认）：未命中缓存时调高德真实路网（`provider=amap`）。
    `real=False`：一律估算（毫秒级、不消耗配额），用于"先求解出站点顺序"的第一阶段。
    未命中缓存且 `real=False` 时按估算降级（§13），`estimated=True`。
    """
    if not coords:
        return {}
    result = amap.get_route_matrix(
        db, candidate_ids, coords=coords, mode="driving", real=real
    )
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
    rail_minutes: dict[str, int] | None = None,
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
            "stay_minutes": stay_minutes_of(p), "walk_intensity": p.walk_intensity,
            "ticket_cny": c.ticket.total, "ticket_known": c.ticket.known,
            "category": p.category,
            # 多城排程需要城市维度来按城市分天（见 solver.model.split_days）
            "city": p.city or "",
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
        origin_city=_origin_city(origin, slots),
        party_adults=slots.party.adults,
        party_elders=slots.party.elders,
        party_children=slots.party.children,
        locked_ids=list(slots.must_visit or []),
        matrix=matrix or None,
        relax_budget=relax_budget,
        relax_walk=relax_walk,
        rail_minutes=rail_minutes or None,
        # 闭环/过渡日所需的城市中心坐标：求解器是纯计算模块（进程池无 DB、
        # 不 import agent 层），坐标必须随 payload 传入。
        city_centers=_city_centers_payload(),
        close_loop=True,
        # 尊重用户声明的目的地先后（"先去桂林再去柳州"不该被候选数量翻转）
        destination_order=list(slots.destination or []),
    )
    return {"request": asdict(req), "pois": pois}


def _city_centers_payload() -> dict[str, list[float]]:
    """城市中心坐标表（供求解器计算每日闭环终点）。

    只取 `CITY_CENTERS` 里已有的 14 城；缺失城市由求解器退化为"以末站为终点"，
    不猜坐标。
    """
    from app.agent.slot_policy import CITY_CENTERS

    return {name: [lat, lng] for name, (lat, lng, _label) in CITY_CENTERS.items()}


def _origin_city(origin, slots: SlotsIn) -> str:
    """推断出发地所在城市（中文名）。

    优先用出发地名称里的城市名（「桂林北站」→ 桂林市）；
    名称里没有时，用 destination 的第一个（多城时起点通常就是第一城）。
    都推不出来返回空串——求解器会退化成"不判跨城"，行为与改造前一致。
    """
    from app.agent.slot_policy import CITY_CHOICES

    name = ""
    if origin is not None:
        name = origin.name_zh or origin.name or ""
    for _code, cn in CITY_CHOICES:
        # 「桂林市」的「桂林」出现在「桂林北站」里
        if cn[:2] and cn[:2] in name:
            return cn
    if slots.destination:
        return slots.destination[0]
    return ""


def rail_minutes_map(db: Session) -> dict[str, int]:
    """从 `fact_records` 读城市间铁路接驳时长，供求解器跨城使用。

    数据源：`scripts/import_transfers.py` 导入的 `transfer` 类事实，
    `answer_value` 形如 `{"from_city": "南宁市", "to_city": "桂林市", "minutes": 130}`。
    返回 `{"南宁市->桂林市": 130, ...}`；无数据返回 `{}`（求解器会用惩罚值兜底）。
    """
    from app.models import FactRecord

    out: dict[str, int] = {}
    rows = db.query(FactRecord).filter(
        FactRecord.category == "transfer", FactRecord.status == "active"
    ).all()
    for r in rows:
        val = r.answer_value or {}
        if not isinstance(val, dict):
            continue
        a, b = val.get("from_city"), val.get("to_city")
        raw_minutes = val.get("minutes")
        if not isinstance(raw_minutes, (int, float, str)):
            continue
        try:
            minutes = int(raw_minutes)
        except (TypeError, ValueError):
            continue
        if a and b and minutes > 0:
            out[f"{a}->{b}"] = minutes
    return out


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

# 游玩时长差异化兜底
# --------------------------------------------------------------------------
# 导入脚本（import_pois / import_scenic_cities）把 scenic 的 stay_minutes 写死
# 成模型默认 60，导致生成的行程"每个点都恰好玩 1 小时"——小点拖沓、大点赶路。
# 无法从数据区分"真是 60"与"导入默认 60"，这里按体力强度做保守差异化，
# 且只在值仍等于导入默认时生效：运营在后台 PATCH 过 stay_minutes 的点位不受影响。
# food / market 保持 60（一顿饭/一次采购的合理口径）。
DEFAULT_STAY_BY_INTENSITY: dict[int, int] = {1: 75, 2: 105, 3: 150}


def stay_minutes_of(poi: Poi) -> int:
    raw = int(poi.stay_minutes or 0)
    if poi.category == "food":
        return raw or 60
    if raw == 60 and poi.category == "scenic":
        return DEFAULT_STAY_BY_INTENSITY.get(int(poi.walk_intensity or 2), 90)
    return raw or 60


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


def run_validate(
    plan: dict,
    slots: SlotsIn,
    db: Session,
    *,
    candidates: list[ledger.Candidate] | None = None,
    fact_index: dict | None = None,
) -> dict:
    """独立重算校验（铁律 4）。

    ``candidates`` / ``fact_index`` 可由调用方预加载（重构后的 `FactBundle`），
    避免重复查询；缺省时按需从 DB 加载，行为与改造前完全一致。
    """
    party = {"adults": slots.party.adults, "elders": slots.party.elders, "children": slots.party.children}
    if candidates is None:
        candidates = ledger.load_candidates(db, slots.opt_in, party, cities=slots.destination or None)
    windows = {c.poi.id: {"open": c.window.open, "close": c.window.close, "entry_cutoff": c.window.entry_cutoff,
                          "grade": c.window.grade, "multi": c.window.multi, "fact_ids": c.window.fact_ids}
               for c in candidates}
    if fact_index is None:
        fact_index = ledger.fact_index(db, set(fact_ids_of(plan)))
    return validate(plan, slots.model_dump(), fact_index, windows)


def current_candidates(db: Session, slots: SlotsIn) -> list[ledger.Candidate]:
    party = {"adults": slots.party.adults, "elders": slots.party.elders, "children": slots.party.children}
    return ledger.load_candidates(db, slots.opt_in, party, cities=slots.destination or None)


def clear_candidate_cache() -> None:
    """保留接口兼容；候选每次按需查询，避免陈旧缓存。"""
    return None


# ---------------- 生成 ----------------

def _trim_for_matrix(
    candidates: list[ledger.Candidate], slots: SlotsIn, *, per_slot_factor: int = 3
) -> list[ledger.Candidate]:
    """按容量把候选裁剪到「求解器真正会用到的量级」，控制路网请求数。

    为什么必须裁：`build_matrix` 对候选做两两组合。170 个候选 = 1.4 万条腿，
    接真实高德路网后每条腿一次 HTTP → 配额（日 800）当天耗尽、单次生成要等十几分钟
    （实测：一次多城生成超过 10 分钟没跑完）。

    裁剪口径：
    - 求解器每天最多排 `poi_cap`（relaxed=5）个点，`days` 天最多用到 `days * cap` 个
    - 乘 `per_slot_factor`（默认 3）留出选择余地，避免把好点位裁掉
    - 每天额外保留 1 个餐饮点（餐饮单独计入，不占 scenic 名额）
    - 按**公开评分降序**优先保留（有评分的高质量点位先留下），评分相同按 id 稳定排序
    - 锁定项（must_visit）无条件保留

    裁剪后仍是"候选集"，求解器在其中自由组合；只是不再对全库做笛卡尔积。
    """
    if not candidates:
        return candidates

    days = max(1, slots.days)
    cap = PARAMS.poi_cap.get(slots.rhythm, 5)
    budget_slots = days * cap * per_slot_factor + days  # +days：给餐饮留名额

    if len(candidates) <= budget_slots:
        return candidates

    locked_ids = set(slots.must_visit or [])
    locked = [c for c in candidates if c.poi.id in locked_ids]
    rest = [c for c in candidates if c.poi.id not in locked_ids]

    def score(c: ledger.Candidate) -> tuple[float, float, int]:
        # 评分优先（高→低），无评分的排后面；同分按是否有票务信息、再按 id
        raw_rating = getattr(c.poi, "rating", None)
        rating = -1.0
        if raw_rating is not None:
            try:
                rating = float(raw_rating)
            except (TypeError, ValueError):
                rating = -1.0
        has_ticket = 1.0 if c.ticket.known else 0.0
        return (-rating, -has_ticket, c.poi.id)

    rest.sort(key=score)

    # 餐饮与景区分开裁：保证每天都能分到一个餐饮点，不被高分景区挤掉
    foods = [c for c in rest if c.poi.category == "food"][: days * per_slot_factor]
    others = [c for c in rest if c.poi.category != "food"]
    remaining = max(0, budget_slots - len(locked) - len(foods))
    return locked + foods + others[:remaining]


def refine_legs_with_real_network(
    db: Session,
    plan: dict[str, Any],
    slots: SlotsIn,
    candidates: list[ledger.Candidate] | None = None,
) -> dict[str, Any]:
    """用真实高德路网时长重算行程各段的到达/离开时刻。

    为什么只做"最终行程"而不是全候选：
    候选集笛卡尔积是几千条腿，每条 0.5 秒、还要吃日配额；
    而一条行程真正用到的腿只有十几条。先估算求解定顺序，再对结果精修，
    既拿到真实路网数据，又把请求数控制在一二十次。

    失败一律保留原值（估算），不阻断行程生成。
    只处理 `estimated=True` 的腿；已实测的跳过（缓存命中/重复调用）。
    """
    if not slots.origin or not isinstance(plan, dict):
        return plan
    days = plan.get("days") or []
    if not days:
        return plan

    from app.integrations import amap as _amap

    # stop 里没有坐标（plan 只带 poi_id），从候选集补
    coord_of: dict[int, tuple[float, float]] = {}
    for c in candidates or []:
        try:
            coord_of[c.poi.id] = (float(c.poi.lng), float(c.poi.lat))
        except (TypeError, ValueError):
            continue

    origin_pt = (float(slots.origin.lng), float(slots.origin.lat))
    for day in days:
        stops = day.get("stops") or []
        if not stops:
            continue
        cur = _to_min_safe(day.get("start_time") or slots.start_time)
        prev_pt = origin_pt
        for stop in stops:
            # 用餐占位：没有路网可精修，保持「紧接着上一站开始用餐」的语义，
            # 只把链路时间重算一遍，保证校验器的顺序重算仍然自洽。
            if stop.get("category") == "meal":
                stay = int(stop.get("stay_minutes") or 60)
                travel = dict(stop.get("travel") or {})
                # 用餐占位要落回餐窗（真路网重算把上一站推后/提前都可能发生）；
                # 空档（等待）写进 travel.minutes，保证校验器链路重算仍然自洽。
                key = stop.get("meal_key")
                at = cur
                for idx, (w_open, _w_close) in enumerate(PARAMS.meal_windows):
                    if (idx == 0 and key == "lunch") or (idx == 1 and key == "dinner"):
                        at = max(cur, _to_min_safe(w_open))
                        break
                gap = max(0, at - cur)
                travel.update({"minutes": gap, "mode": "rest", "estimated": False,
                               "buffer_minutes": 0, "wait_minutes": 0})
                stop["travel"] = travel
                stop["arrive"] = _to_hhmm_safe(at)
                stop["leave"] = _to_hhmm_safe(at + stay)
                cur = at + stay
                continue
            travel = stop.get("travel") or {}
            pid = stop.get("poi_id")
            pt = coord_of.get(pid) if isinstance(pid, int) else None
            if travel.get("estimated", True) and pt is not None:
                # 走带缓存的版本：同一对点位重复生成时不再消耗配额
                leg = _amap.cached_driving_leg(db, prev_pt, pt)
                if leg is not None:
                    travel["minutes"] = leg.minutes
                    travel["distance_m"] = leg.distance_m
                    travel["mode"] = "driving"
                    travel["estimated"] = False
                    stop["travel"] = travel
            # 按（可能更新过的）腿时长重算本段时刻
            minutes = int(travel.get("minutes") or 0)
            buffer = int(PARAMS.leg_buffer_min)
            arrive = cur + minutes + buffer
            wait = 0
            stay = int(stop.get("stay_minutes") or 60)
            if stop.get("category") == "food":
                # 真实路网时长与估算有偏差，可能把求解器锚在餐窗里的饭点冲出去。
                # 这里按餐窗重新对齐（尽力而为：实在放不进去就保留原值，不在此丢弃）。
                for w_open, w_close in PARAMS.meal_windows:
                    wo, wc = _to_min_safe(w_open), _to_min_safe(w_close)
                    a = max(arrive, wo)
                    if a + stay <= wc:
                        wait = a - arrive
                        arrive = a
                        break
            leave = arrive + stay
            travel["buffer_minutes"] = buffer
            travel["wait_minutes"] = wait
            stop["travel"] = travel
            stop["arrive"] = _to_hhmm_safe(arrive)
            stop["leave"] = _to_hhmm_safe(leave)
            cur = leave
            if pt is not None:
                prev_pt = pt
        day["end_time"] = _to_hhmm_safe(cur)
    return plan


def _stop_latlng(stop: dict[str, Any]) -> tuple[float | None, float | None]:
    lat, lng = stop.get("lat"), stop.get("lng")
    if lat is None or lng is None:
        return None, None
    try:
        return float(lat), float(lng)
    except (TypeError, ValueError):
        return None, None


def _to_min_safe(hhmm: str | None) -> int:
    from app.solver.model import to_min

    try:
        return to_min(hhmm or "09:00")
    except Exception:
        return 9 * 60


def _to_hhmm_safe(minutes: int) -> str:
    from app.solver.model import to_hhmm

    return to_hhmm(max(0, int(minutes)))


def generate_itinerary(
    db: Session,
    slots: SlotsIn,
    locale: str,
    *,
    owner: dict[str, Any],
    conversation_id: int | None = None,
    title: str | None = None,
    persist: bool = True,
    relax_budget: bool = False,
    relax_walk: bool = False,
) -> tuple[Itinerary | None, dict]:
    """求解 + 校验 + 落库。返回 (itinerary, detail)；无解时返回冲突方案（§8.5）。

    ``relax_budget`` / ``relax_walk`` 是重构后规划服务"有限次修复"用的放宽开关，
    透传给 `build_payload`（求解器侧已有对应字段）；默认 False，行为与改造前一致。
    """
    if slots.origin is None:
        raise ApiError("VALIDATION_ERROR", "请先选择出发地（origin 无默认值）")

    candidates = current_candidates(db, slots)
    # 矩阵规模控制：`build_matrix` 对候选做两两组合，170 个候选 ≈ 1.4 万条腿。
    # 接真实高德路网后每条腿都是一次 HTTP（实测 0.52s），配额当天就会耗尽、
    # 单次生成要等好几分钟。这里先按容量裁剪到求解器真正会用到的量级。
    candidates = _trim_for_matrix(candidates, slots)
    coords = _coords_of(candidates, slots.origin)
    # 第一阶段：用**估算**矩阵求解（不消耗配额、毫秒级），得到站点顺序。
    # 第二阶段（见下方 `_refine_matrix_with_real_legs`）只对最终行程里的腿取实测路网。
    # 这样每次生成的路网请求数 ≈ 行程站点数（约 10-20 条），而不是候选集的笛卡尔积。
    matrix = build_matrix(db, coords, [c.poi.id for c in candidates], real=False)
    payload = build_payload(slots, candidates, matrix, rail_minutes=rail_minutes_map(db),
                            relax_budget=relax_budget, relax_walk=relax_walk)
    result = solve_payload(payload)

    if not result.get("feasible"):
        options = conflict_options(db, slots, candidates, coords, matrix, result.get("reason", "infeasible"))
        detail: dict[str, Any] = {
            "itinerary_id": None, "version": 1, "status": "failed", "locale": locale,
            "solver_stats": result.get("stats"), "validator_report": None, "plan": {},
            "conflict_options": options, "warnings": [],
        }
        return None, detail

    # dropped 原来是一串 poi id（前端可信度详情里显示的就是 4、3 这种数字），
    # 换成点位名，用户才知道「哪些候选被放弃了」。
    stats = result.get("stats") or {}
    id2name = {str(c.poi.id): (c.poi.name_zh or c.poi.name) for c in candidates}
    stats["dropped"] = [id2name.get(str(x), str(x)) for x in stats.get("dropped") or []]

    plan = enrich_plan(db, result["plan"], candidates, slots, locale)
    # 第二阶段：对**最终行程里实际用到的腿**取真实高德路网时长，重算到达/离开时刻。
    # 只处理这十几条腿（而不是候选集笛卡尔积），把 unverified_segments 消掉，
    # 让行程状态能如实升到 validated。
    plan = refine_legs_with_real_network(db, plan, slots, candidates)
    # C1：尾部空天降级（必须在校验之前——否则 EMPTY_DAY 会把整份行程打成 failed）
    shortfall = drop_unfilled_days(plan, slots.days)
    if shortfall:
        stats["days_shortfall"] = True
    report = run_validate(plan, slots, db)
    status = status_from_report(report)
    # ---- 校验 fail-closed + 有限次修复（设计文档 §5.5 / §5.6）----
    # 改造前：校验只给一个布尔值，页面显示"校验未通过"却无失败项、无修复，
    # 结果仍当最终方案交付（文档 §1.1 缺陷 7）。
    # 现在：有 hard 失败 → 走修复器（≤2 轮，幂等、不调 LLM）→ 重校验；
    #       修好记 repaired，修不好记 degraded 并把 issues 一并返回，**不静默通过**。
    repair_logs: list[dict[str, Any]] = []
    if report.get("errors"):
        try:
            from app.validator.checker import build_verdict as _build_verdict
            from app.validator.repair import repair as _repair

            def _travel_of(prev: dict | None, cur: dict):
                travel = (cur or {}).get("travel") or {}
                return (int(travel.get("minutes") or 0),
                        str(travel.get("mode") or "transit"),
                        int(travel.get("distance_m") or 0),
                        bool(travel.get("estimated")))

            verdict_obj = _build_verdict(plan, {}, report=report)
            repaired = _repair(plan, verdict_obj, travel_of=_travel_of,
                               revalidate=lambda p: run_validate(p, slots, db))
            if repaired.applied:
                repair_logs = [r.as_dict() for r in repaired.applied]
                report = run_validate(plan, slots, db)
                report.setdefault("verdict", {})["repairs"] = repair_logs
                report["verdict"]["status"] = repaired.verdict.status
                status = status_from_report(report)
                if repaired.verdict.status == "degraded":
                    status = "failed"
        except Exception as exc:  # 修复器故障不应吞掉整条链路
            logger.warning("repair_pipeline_failed",
                           extra={"extra_fields": {"conv_id": conversation_id, "err": str(exc)}})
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


def _poi_block_reason(db: Session, poi: Poi, opt_in: list[str]) -> str | None:
    """仅拒绝「事实明示不可用」的点位（hours 事实全部 blocked）。

    为什么不再拒绝 NO_WINDOW：自动规划时「没 hours 事实就不排」是对的——
    不编造营业时间。但**用户点名要加**的途径点再拿同一条规则硬拒，就是把
    保守变成挡用户（实测：联调库仅 22 条 facts，667 个 POI 绝大多数没有
    hours 事实，添加途径点几乎必报「没有可用时间窗」）。
    改为：无事实 → 保守参考窗继续尝试（见 `_candidates_for_ids`），stop
    带 REFERENCE_WINDOW 警告如实标注；求解器放不下时仍报 NO_FIT。
    """
    facts = ledger.load_facts(db, poi_ids={poi.id}).get(poi.id, [])
    hours = [f for f in facts if f.category == "hours" and f.status == "active"]
    if hours and all(f.constraint_grade == "blocked" for f in hours):
        return "POI_BLOCKED"
    return None


def _candidates_for_ids(db: Session, slots: SlotsIn, poi_ids: set[int]) -> list[ledger.Candidate]:
    """局部重排的候选集：**直接复用 `ledger.load_candidates` 的口径**。

    为什么不自己查：候选窗口口径必须与校验器（run_validate → load_candidates）
    完全一致——实测教训：这里自造兜底窗（08:00–18:00）与 load_candidates 的
    参考窗（08:30–17:30 / entry 16:30）不一致，求解器按宽窗排、校验器按窄窗拦，
    每次加途径点都 INFEASIBLE。口径只有一份，就是台账层这份。
    """
    wanted = set(poi_ids)
    out = [c for c in ledger.load_candidates(db, slots.opt_in, slots.party.model_dump(),
                                             cities=None)  # 不按目的地过滤：用户点名的点可能跨城
           if c.poi.id in wanted]
    found = {c.poi.id for c in out}
    missing = wanted - found
    if missing:
        # load_candidates 仍没给出的点（极罕见）：按 window_from_poi 兜底；
        # blocked 点已在 _poi_block_reason 拒绝，不会走到这。
        pois = db.query(Poi).filter(Poi.id.in_(missing)).all()
        facts = ledger.load_facts(db, poi_ids=missing)
        party = {"adults": slots.party.adults, "elders": slots.party.elders, "children": slots.party.children}
        for p in pois:
            win = ledger.poi_window(facts.get(p.id, []), p.category, slots.opt_in, p.id)
            if win is None:
                win = ledger.window_from_poi(p)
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


def _day_poi_ids(days: list[dict], day_index: int) -> list[int]:
    """取某一天的站点 poi_id 列表（越界返回空）。"""
    if not (1 <= day_index <= len(days)):
        return []
    return [int(s["poi_id"]) for s in days[day_index - 1].get("stops", [])]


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


# ---------------- 途经点放置建议（LLM 推荐 + 规则兜底） ----------------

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


async def suggest_placements(db: Session, itinerary: Itinerary, poi_ids: list[int]) -> dict:
    """为待添加的途经点给出「哪一天 + 上午/中午/晚上」的推荐。

    LLM 失败（未配 key / 熔断 / 超时 / 输出不可解析）逐点走规则兜底，
    保证端点永远返回可执行的 placements——前端以此作为对话框的默认选中项。
    """
    plan = itinerary.plan_json or {}
    pois = db.query(Poi).filter(Poi.id.in_(poi_ids)).all()
    by_id = {p.id: p for p in pois}
    valid_days = {int(d.get("day_index") or i + 1) for i, d in enumerate(plan.get("days", []))}
    slots_dump = itinerary.request_json or {}

    suggestions: dict[int, dict] = {}
    source = "heuristic"
    if pois:
        day_summary = _plan_day_summary(plan)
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


# ---------------- 冲突两方案 ----------------

def _solve_variant(db, slots, candidates, coords, matrix, *, relax_budget=False, relax_walk=False, drop_ids=None) -> dict:
    payload = build_payload(slots, candidates, matrix, relax_budget=relax_budget, relax_walk=relax_walk,
                            drop_ids=drop_ids, rail_minutes=rail_minutes_map(db))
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
    # 方案一"少看点"：逐级舍弃非锁定站点直到可行。
    # 下限：每天至少保留 1 站（整体至少 max(1, days) 站）。没有下限的话，预算极紧时
    # 会一路丢到 0 站，而 `_global_check` 不判空行程，于是得到一个 feasible=True 的
    # 空方案——用户点它只会拿到「0 站 + 已验证」。丢到下限仍不可行就不给这个方案。
    min_stops = max(1, slots.days)

    def _stop_total(outcome: dict) -> int:
        return sum(len(d.get("stops", [])) for d in (outcome.get("plan") or {}).get("days", []))

    drop_ids: list[int] = []
    less = _solve_variant(db, slots, candidates, coords, matrix, drop_ids=set(drop_ids))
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
        # 两套放宽都不可行：返回一条**没有 plan** 的说明项，由上层提示"无可行方案"。
        # 关键：`plan` 必须是 None 而不是 {}。原先给 {}，用户点了这个选项后
        # fsm 会拿 {} 去 run_validate({}) —— 空 plan 校验必然通过，
        # 于是创建一条 plan_json={} 的空行程（"报告生成失败"的根源之一）。
        options.append({
            "key": "less", "title_key": "conflict.none.title", "desc_key": "conflict.none.desc",
            "stats": {"relaxations": []}, "plan": None, "itinerary_id": None,
        })
    return options
