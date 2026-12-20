"""行程生成链路：候选集 → payload → 求解 → 校验 → 行程对象。

调用顺序（`generate_itinerary` 内部）：
1. `_candidates_for_ids` 取候选点（复用台账口径，与校验器一致）
2. `build_matrix` 算路网 / `rail_minutes_map` 取铁路时长
3. `build_payload` 组装求解请求
4. `solve_payload` 经进程池求解（池不可用则本进程直解）
5. `run_validate` 校验 → `enrich_plan` 补展示字段 → 落库

**改动注意**：候选窗口口径只有一份（`ledger.load_candidates`），
不要在这里自造兜底窗——实测会导致"求解器排得下、校验器拦掉"。
"""



from __future__ import annotations

import logging
import re
from dataclasses import asdict
from datetime import date
from typing import Any

from sqlalchemy.orm import Session

from app.core import clock
from app.core.errors import ApiError
from app.core.logging import log
from app.facts import ledger
from app.integrations import amap
from app.models import Itinerary, Poi
from app.schemas.slots import OriginIn, SlotsIn
from app.solver.model import PoiInput, SolveOutcome, SolveRequest, solve, to_min
from app.solver.params import PARAMS
from app.solver.pool import SolveBusy
from app.validator.checker import validate

# 游玩时长差异化兜底
# --------------------------------------------------------------------------
# 导入脚本（import_pois / import_scenic_cities）把 scenic 的 stay_minutes 写死
# 成模型默认 60，导致生成的行程"每个点都恰好玩 1 小时"——小点拖沓、大点赶路。
# 无法从数据区分"真是 60"与"导入默认 60"，这里按体力强度做保守差异化，
# 且只在值仍等于导入默认时生效：运营在后台 PATCH 过 stay_minutes 的点位不受影响。
# food / market 保持 60（一顿饭/一次采购的合理口径）。
DEFAULT_STAY_BY_INTENSITY: dict[int, int] = {1: 75, 2: 105, 3: 150}



#: 需提前预约的信号词（在 `pois.tags` / `theme` / 名称里找）。
#: 来源：20 条人工审核行程里反复出现的「遇龙河要提前一晚抢票」「德天要预约」
#: 「漓江竹筏需实名预约」——排进行程但没提示，用户到现场才发现没票。
_ADVANCE_BOOKING_RE = re.compile(
    r"需预约|要预约|预约制|限流|抢票|提前订|实名|限乘|一票难求|每日限"
    r"|boat|raft|cruise"  # 竹筏/游船类几乎都要预约
)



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



def _city_centers_payload() -> dict[str, list[float]]:
    """城市中心坐标表（供求解器计算每日闭环终点）。

    只取 `CITY_CENTERS` 里已有的 14 城；缺失城市由求解器退化为"以末站为终点"，
    不猜坐标。
    """
    from app.agent.slot_policy import CITY_CENTERS

    return {name: [lat, lng] for name, (lat, lng, _label) in CITY_CENTERS.items()}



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



def _needs_advance_booking(poi: Any) -> bool:
    """该 POI 是否需要提前预约/抢票（确定性判定，不猜）。

    判据（任一命中即 True）：
    1. `tags` 里有预约/限流/抢票等标注；
    2. `theme` 含竹筏/游船类（这类几乎都要预约）；
    3. 名称里含「竹筏」「游船」「漂流」等需排期的项目。
    """
    text = " ".join([
        str(getattr(poi, "tags", "") or ""),
        str(getattr(poi, "theme", "") or ""),
        str(getattr(poi, "name_zh", "") or ""),
    ])
    return bool(_ADVANCE_BOOKING_RE.search(text))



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



def _solve_direct(payload: dict) -> dict:
    req = SolveRequest(**payload["request"])
    pois = [PoiInput(**p) for p in payload["pois"]]
    outcome: SolveOutcome = solve(req, pois)
    return {"feasible": outcome.feasible, "reason": outcome.reason, "plan": outcome.plan, "stats": outcome.stats}



def _solve_variant(db, slots, candidates, coords, matrix, *, relax_budget=False, relax_walk=False, drop_ids=None) -> dict:
    payload = build_payload(slots, candidates, matrix, relax_budget=relax_budget, relax_walk=relax_walk,
                            drop_ids=drop_ids, rail_minutes=rail_minutes_map(db))
    return solve_payload(payload)



def _stop_latlng(stop: dict[str, Any]) -> tuple[float | None, float | None]:
    lat, lng = stop.get("lat"), stop.get("lng")
    if lat is None or lng is None:
        return None, None
    try:
        return float(lat), float(lng)
    except (TypeError, ValueError):
        return None, None



def _to_hhmm_safe(minutes: int) -> str:
    from app.solver.model import to_hhmm

    return to_hhmm(max(0, int(minutes)))



def _to_min_safe(hhmm: str | None) -> int:

    try:
        return to_min(hhmm or "09:00")
    except Exception:
        return 9 * 60



def _today_iso() -> str:
    return clock.today_iso()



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
            "name_th": p.name_th or "", "address_zh": p.address_zh or "",
            "lat": float(p.lat), "lng": float(p.lng),
            "stay_minutes": stay_minutes_of(p), "walk_intensity": p.walk_intensity,
            "ticket_cny": c.ticket.total, "ticket_known": c.ticket.known,
            "category": p.category,
            # 多城排程需要城市维度来按城市分天（见 solver.model.split_days）
            "city": p.city or "",
            # 主题：供 `poi_type_repeated` 判断"连看两个溶洞"这类审美重复
            "theme": getattr(p, "theme", "") or "",
            # 预约标记：供 `advance_booking_missing` 提示"排进去了但要先抢票"。
            # 数据来源：`pois.tags` 含「需预约/限流/抢票」等标注。
            "advance_booking": _needs_advance_booking(p),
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



def current_candidates(db: Session, slots: SlotsIn) -> list[ledger.Candidate]:
    party = {"adults": slots.party.adults, "elders": slots.party.elders, "children": slots.party.children}
    return ledger.load_candidates(db, slots.opt_in, party, cities=slots.destination or None)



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
    # 延迟导入：打破 build ↔ conflict ↔ present 的循环依赖（见包 __init__ 说明）
    from app.services.itinerary.conflict import conflict_options
    from app.services.itinerary.present import status_from_report, to_detail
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

            # 闭馆日规则查询：修复器据此把「周一闭馆的馆」挪到其他天。
            # 不传这个闭包，`_reschedule_or_replace` 会直接 return False，
            # 闭馆日修复形同虚设（交付包发现 #9 的根因）。
            _closed_cache: dict[int, str] = {}

            def _closed_of(poi_id: int) -> str:
                if poi_id in _closed_cache:
                    return _closed_cache[poi_id]
                rule = ""
                try:
                    poi = db.get(Poi, poi_id)
                    rule = (getattr(poi, "closed_days", None) or "") if poi else ""
                except Exception:
                    rule = ""
                _closed_cache[poi_id] = rule
                return rule

            verdict_obj = _build_verdict(plan, {}, report=report)
            repaired = _repair(plan, verdict_obj, travel_of=_travel_of,
                               revalidate=lambda p: run_validate(p, slots, db),
                               closed_of=_closed_of,
                               start_date=getattr(slots, "start_date", None))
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



logger = logging.getLogger("zhiyou.itinerary")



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



def solve_payload(payload: dict) -> dict:
    """经进程池求解；池故障时按部署档位决定是否降级（§13）。

    - 锁被占用（`SolveBusy`）→ 抛 ApiError RATE_LIMITED（HTTP 429），
      不再返回 None 让上层静默直解——互斥/排队上限必须真实生效。
    - 其他池故障（超时/进程崩溃）：single 档位记录 warning 后降级进程内直解；
      multi 档位直接抛 INTERNAL，禁止多实例下静默直解打爆 CPU。
    """
    # 通过**包模块**取 `solve_queued`：测试用
    # `monkeypatch.setattr(svc, "solve_queued", ...)` 打桩，
    # 直接引用本模块导入的名字会让 patch 失效。
    from app.services import itinerary as _svc_pkg

    try:
        return _svc_pkg.solve_queued(payload)
    except SolveBusy:
        raise ApiError("RATE_LIMITED", "求解通道繁忙，请稍后重试") from None
    except Exception as exc:
        log(logger, logging.WARNING, "solve_pool_failed", err=str(exc))
        # 同上：配置也从包模块读，保证 patch 生效
        if _svc_pkg.get_settings().deployment_mode == "multi":
            raise ApiError("INTERNAL", "求解服务暂不可用，请稍后重试") from exc
        # `_solve_direct` 同样走包模块（测试会 patch `svc._solve_direct`）
        return _svc_pkg._solve_direct(payload)



def stay_minutes_of(poi: Poi) -> int:
    raw = int(poi.stay_minutes or 0)
    if poi.category == "food":
        return raw or 60
    if raw == 60 and poi.category == "scenic":
        return DEFAULT_STAY_BY_INTENSITY.get(int(poi.walk_intensity or 2), 90)
    return raw or 60

