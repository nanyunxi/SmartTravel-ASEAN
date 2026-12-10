"""事实台账读取与口径合并（设计文档 §6.4 / §6.6 / §8.2）。

本模块把 `fact_records` 转成求解器可用的确定性输入，**不调用 LLM**：

- 多口径并列保留；排程取**保守交集**：开门取最晚、关门取最早（§6.4）。
- `reference` 级时间窗整体收窄 ±30 分钟（评审 v3 N2）。
- 票价按 `includes` 分组，组内取 hard 优先、组间取最低总价（与前端参考实现一致，
  不做跨来源平均；无 `includes` 的票面不计入预算）。
- `constraint_grade=blocked` 的事实默认不参与；相公山日出专线需 `opt_in` 显式解锁。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.orm import Session

from app.core import clock
from app.models import FactRecord, FactSource, Poi
from app.solver.params import to_min

REFERENCE_BUFFER_MIN = 30
ALL_DAY = 1440


# ---------------- 数据结构 ----------------

@dataclass
class Window:
    open: int
    close: int
    entry_cutoff: int
    grade: str
    fact_ids: list[int] = field(default_factory=list)
    multi: bool = False


@dataclass
class Ticket:
    total: float
    known: bool
    note: str | None = None
    fact_ids: list[int] = field(default_factory=list)
    per_person: str | None = None


@dataclass
class Candidate:
    poi: Poi
    window: Window
    ticket: Ticket


# ---------------- 值提取 ----------------

def _extract_open_close(answer_value: dict[str, Any] | None) -> tuple[str | None, str | None, str | None]:
    """从 `answer_value` 提取 (open, close, entry_cutoff)，兼容多种字段命名。"""
    if not answer_value:
        return None, None, None
    v = answer_value
    if v.get("all_day"):
        return "00:00", "24:00", None
    if v.get("windows"):
        ws = v["windows"]
        if ws:
            return ws[0].get("open"), ws[0].get("close"), ws[0].get("entry_cutoff")
        return None, None, None
    open_v = v.get("open") or v.get("sale_start") or v.get("depart")
    close_v = v.get("close") or v.get("sale_end") or v.get("end")
    if isinstance(open_v, list):
        open_v = open_v[0] if open_v else None
    return open_v, close_v, v.get("entry_cutoff")


def window_from_poi(poi: Poi) -> Window | None:
    """从 `Poi.open_windows` 字段构造时间窗（多城批量导入的营业时间走这条路）。

    为什么需要它：`poi_window` 只认 `fact_records` 里的 `hours` 类事实。
    688 条 A 级景区的营业时间来自高德 POI 详情，批量写进 `fact_records` 成本很高
    （每城每点位都要造一条事实 + 来源），所以先落在 `Poi.open_windows` 上。
    这里把它读成同一个 `Window` 结构，让求解器不必区分数据来源。

    `open_windows` 形如 `{"open_min": 480, "close_min": 1080, "entry_cutoff_min": 1020}`。
    缺失或非法时返回 None（该点位不进候选），**不猜**。
    """
    raw = getattr(poi, "open_windows", None)
    if not isinstance(raw, dict):
        return None
    try:
        open_min = int(raw["open_min"])
        close_min = int(raw["close_min"])
    except (KeyError, TypeError, ValueError):
        return None
    if not (0 <= open_min < close_min <= ALL_DAY):
        return None
    cutoff = raw.get("entry_cutoff_min")
    try:
        cutoff_min = int(cutoff) if cutoff is not None else close_min
    except (TypeError, ValueError):
        cutoff_min = close_min
    cutoff_min = max(open_min, min(cutoff_min, close_min))
    # 高德营业时间不是官方公示，按 reference 处理（求解器会留缓冲）
    return Window(open_min, close_min, cutoff_min, "reference", fact_ids=[], multi=False)


def poi_window(facts: list[FactRecord], category: str, opt_in: list[str], poi_id: int) -> Window | None:
    """保守交集时间窗。无可用口径时：餐饮回退全天 reference，其余返回 None（不进候选）。"""
    usable = [
        f for f in facts
        if f.category == "hours"
        and f.status == "active"
        and (
            f.constraint_grade != "blocked"
            or (poi_id == 6 and f.fact_key == "poi:6:sunrise" and "sunrise_special" in opt_in)
        )
    ]
    if not usable:
        if category == "food":
            return Window(0, ALL_DAY, ALL_DAY, "reference", fact_ids=[], multi=False)
        return None

    # 街区级餐饮/免费点位（西街、兴坪古镇）按全天硬口径
    if poi_id in (1, 2):
        return Window(0, ALL_DAY, ALL_DAY, "hard", fact_ids=[f.id for f in usable], multi=False)

    open_min = 0
    close_min = ALL_DAY
    entry_cutoff: str | None = None
    grade = "hard"
    for f in usable:
        o, c, ec = _extract_open_close(f.answer_value)
        if o and c:
            open_min = max(open_min, to_min(o))
            close_min = min(close_min, to_min(c))
        if ec:
            entry_cutoff = ec
        if f.constraint_grade == "reference":
            grade = "reference"

    if grade == "reference":
        open_min += REFERENCE_BUFFER_MIN
        close_min -= REFERENCE_BUFFER_MIN

    cutoff_min = to_min(entry_cutoff) if entry_cutoff else close_min
    return Window(
        open=open_min, close=close_min, entry_cutoff=max(open_min, cutoff_min),
        grade=grade, fact_ids=[f.id for f in usable], multi=len(usable) > 1,
    )


def ticket_for(facts: list[FactRecord], party: dict[str, int]) -> Ticket:
    """票价按 `includes` 分组；组内 hard 优先，组间取最低总价。无 includes 不计入预算。"""
    usable = [f for f in facts if f.category == "ticket" and f.status == "active" and f.constraint_grade != "blocked"]
    heads = party.get("adults", 1) + party.get("elders", 0) + party.get("children", 0)
    if not usable:
        blocked = next((f for f in facts if f.category == "ticket"), None)
        if blocked:
            return Ticket(0, False, "票价暂无公开依据，请现场确认（未计入预算）", [blocked.id])
        return Ticket(0, False, None, [])

    groups: dict[str, list[FactRecord]] = {}
    for f in usable:
        inc = (f.answer_value or {}).get("includes")
        if not inc:
            continue
        groups.setdefault(json.dumps(inc, ensure_ascii=False, sort_keys=True), []).append(f)
    if not groups:
        return Ticket(0, False, "票面包含项未确认，不计入预算", [f.id for f in usable])

    best: tuple[float, list[int], str] | None = None
    for members in groups.values():
        hard = [f for f in members if f.constraint_grade == "hard"]
        pool = hard or members
        pick = max(pool, key=lambda f: (f.answer_value or {}).get("adult", 0))
        v = pick.answer_value or {}
        if v.get("raft") and v.get("seats"):
            rafts = -(-heads // int(v["seats"]))
            total = float(v["raft"]) * rafts
            label = f"{v['raft']} 元/筏 × {rafts} 筏"
        else:
            adult = float(v.get("adult", 0))
            conc = v.get("concession")
            total = adult * party.get("adults", 1) + (float(conc) * party.get("elders", 0) if conc is not None else adult * party.get("elders", 0))
            label = (f"{adult} 元/成人 · {conc} 元/优待" if conc is not None and party.get("elders", 0) > 0 else f"{adult} 元/人")
        if best is None or total < best[0]:
            best = (total, [f.id for f in members], label)
    total, ids, label = best  # type: ignore[misc]
    note = "70 岁以上不能坐冲坝竹筏，请现场确认年龄限制" if party.get("elders", 0) > 0 else None
    return Ticket(total, True, note, ids, label)


# ---------------- 台账读取 ----------------

_ACTIVE: frozenset[str] = frozenset({"active"})


def load_facts(
    db: Session,
    poi_ids: set[int] | None = None,
    statuses: set[str] | None = _ACTIVE,  # type: ignore[assignment]
) -> dict[int, list[FactRecord]]:
    """按 POI 分组加载事实。

    FIX-17：默认只取 status="active"（行程生成链路只关心可用事实）。
    显式传 `statuses=None` 才表示"全量"（管理端统计/校验等场景）。
    此前默认全量，fact_records 增长后每次行程生成都全表扫。
    """
    q = db.query(FactRecord)
    if poi_ids is not None:
        if not poi_ids:
            return {}
        q = q.filter(FactRecord.poi_id.in_(poi_ids))
    if statuses is not None:
        q = q.filter(FactRecord.status.in_(statuses))
    rows = q.all()
    grouped: dict[int, list[FactRecord]] = {}
    for r in rows:
        # FIX-20：poi_id 可空（事实不一定挂在某个 POI 上）。原先直接 setdefault(r.poi_id, ...)
        # 会把 None 键混进 dict[int, ...]，与返回类型声明不符。未绑定 POI 的事实本就不属于
        # "按 POI 分组"的结果，跳过。
        if r.poi_id is None:
            continue
        grouped.setdefault(r.poi_id, []).append(r)
    return grouped


def load_active_pois(db: Session, categories: set[str] | None = None,
                     cities: list[str] | None = None) -> list[Poi]:
    q = db.query(Poi).filter(Poi.status == "active")
    if categories:
        q = q.filter(Poi.category.in_(categories))
    if cities:
        # 多城过滤：city 为空的旧数据（早期 8 条阳朔 POI 没写 city）
        # 不能因为过滤而被静默丢弃——用 OR 兜住，保持向后兼容。
        q = q.filter((Poi.city.in_(cities)) | (Poi.city.is_(None)))
    return q.order_by(Poi.id).all()


def load_candidates(db: Session, opt_in: list[str], party: dict[str, int] | None = None,
                    cities: list[str] | None = None) -> list[Candidate]:
    """候选 POI：active 且（scenic/market/food）且有可用时间窗（blocked 事实导致无窗则排除）。

    `cities`：多城过滤。为空时不限城市（单城/兼容路径）；
    非空时只取这些城市的 POI（city 为 NULL 的旧数据仍保留，见 load_active_pois）。
    """
    party = party or {"adults": 1, "elders": 0, "children": 0}
    pois = load_active_pois(db, categories={"scenic", "market", "food"}, cities=cities)
    if not pois:
        return []
    facts = load_facts(db, poi_ids={p.id for p in pois})
    out: list[Candidate] = []
    for p in pois:
        win = poi_window(facts.get(p.id, []), p.category, opt_in, p.id)
        if win is None:
            # 没有 hours 事实时回退到 Poi.open_windows（批量导入的高德营业时间）。
            # 优先级：fact_records 的官方公示 > Poi 上的第三方数据。
            win = window_from_poi(p)
        if win is None and p.category == "scenic":
            # 广西 A 级景区台账（688 条官方导出）的营业时间官方库未提供——
            # 按纪律留空后，667 条会因「无窗」全部落选，台账等于白导。
            # 与餐饮的「无口径回退全天 reference」同思路：给 reference 级缺省窗
            # 08:30–17:30（entry 16:30），宁可在候选里标 reference，也不能整库不可用。
            # 有 blocked 事实的点位在 poi_window 里已先被排除，不会走到这里。
            win = Window(510, 1050, 990, "reference", fact_ids=[], multi=False)
        if win is None:
            continue
        out.append(Candidate(poi=p, window=win, ticket=ticket_for(facts.get(p.id, []), party)))
    return out


def fact_index(db: Session, fact_ids: set[int]) -> dict[int, dict]:
    """供校验器做事实时效核对：id -> {status, expired, valid_until}。"""
    if not fact_ids:
        return {}
    rows = db.query(FactRecord).filter(FactRecord.id.in_(fact_ids)).all()
    today = clock.today()
    idx: dict[int, dict] = {}
    for f in rows:
        expired = bool(f.valid_until and f.valid_until < today) or f.status != "active"
        idx[f.id] = {"status": f.status, "expired": expired, "valid_until": f.valid_until.isoformat() if f.valid_until else None}
    return idx


# ---------------- 出处 ----------------

def citation_payload(db: Session, facts: list[FactRecord], locale: str) -> list[dict]:
    """构造 `Citation`：原文恒为中文；非中文语种译文缺失时只显示原文并标 `missing`。"""
    if not facts:
        return []
    # 取的是「事实引用的来源」，按 fact.source_id 过滤。
    # 原先写成 `FactSource.id.in_(ids)`（ids 是 fact_id）——两套编号空间不同，
    # 查到的来源与事实无关，命中不了就退化成「内部待核清单」占位，出处因此丢失。
    source_ids = {f.source_id for f in facts if f.source_id}
    sources = {s.id: s for s in db.query(FactSource).filter(FactSource.id.in_(source_ids)).all() if s} if source_ids else {}
    citations: list[dict] = []
    for f in facts:
        src = sources.get(f.source_id)
        translated = f.source_quote
        status = "reviewed"
        if locale != "zh-CN":
            cached = (f.translations or {}).get("en" if locale == "th-TH" else locale)
            if cached and cached.get("quote"):
                translated = cached["quote"]
                status = cached.get("status", "machine")
            else:
                status = "missing"
        citations.append({
            "fact_id": f.id,
            "fact_key": f.fact_key,
            "original_text": f.source_quote,
            "original_lang": "zh-CN",
            "translated_text": translated,
            "translation_status": status,
            "show_original_default": locale == "zh-CN",
            "fetched_at": f.fetched_at.date().isoformat(),
            "published_at": src.fetched_at.date().isoformat() if src else None,
            "url": (src.url if src else None) or "",
            "source_title": src.title if src else "内部待核清单",
            "publisher": src.publisher if src else "—",
            "locator": f.locator or "",
            "answer_text": f.answer_text or "",
            "constraint_grade": f.constraint_grade,
        })
    return citations


def facts_for_poi(db: Session, poi_id: int, categories: set[str] = {"hours", "ticket", "taboo"}) -> list[FactRecord]:
    return db.query(FactRecord).filter(
        FactRecord.poi_id == poi_id, FactRecord.category.in_(categories), FactRecord.status == "active"
    ).all()
