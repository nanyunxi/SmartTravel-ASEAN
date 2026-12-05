"""智能体工具层（设计文档 §5.3）。

10 个工具的确定性实现；参数 schema 校验，缺失回 SLOT_CHECK 补问。
所有数字由 solver / fact_records 产生，工具不产出数字。
"""
from __future__ import annotations

from sqlalchemy.orm import Session

from app.facts import ledger, search, translate
from app.integrations import amap
from app.models import Poi, User, UserMemory
from app.schemas.slots import SlotsIn
from app.services import itinerary as svc
from app.agent.tools.scope_guard import ScopeGuard, TravelScope, GuardResult

__all__ = [
    "search_facts", "get_poi", "get_route_matrix", "solve_itinerary", "validate_itinerary",
    "render_explanation", "translate_fact", "list_conflict_options", "recall_memory", "save_memory",
    "TOOLS", "get_tool", "ScopeGuard", "TravelScope", "GuardResult",
]


# ---------------- 检索 / POI ----------------

def search_facts(db: Session, *, category: str | None = None, poi_id: int | None = None,
                 keywords: str | None = None, limit: int = 50) -> list[dict]:
    return search.as_search_dicts(search.search_facts(db, category=category, poi_id=poi_id, keyword=keywords, limit=limit))


def get_poi(db: Session, poi_id: int | None = None, name: str | None = None) -> dict | None:
    if db is None:
        return None
    if poi_id is not None:
        p = db.get(Poi, poi_id)
    else:
        p = db.query(Poi).filter(Poi.name_zh.ilike(f"%{name}%"), Poi.status == "active").first() if name else None
    if p is None:
        return None
    return {
        "id": p.id, "amap_id": p.amap_id, "name_zh": p.name_zh, "name_vi": p.name_vi, "name_en": p.name_en,
        "category": p.category, "lat": float(p.lat), "lng": float(p.lng), "address_zh": p.address_zh,
        "stay_minutes": p.stay_minutes, "walk_intensity": p.walk_intensity, "lang_service": p.lang_service,
        "status": p.status,
    }


def get_route_matrix(db: Session, poi_ids: list[int], mode: str = "driving",
                     coords: dict[int, tuple[float, float]] | None = None) -> dict:
    return amap.get_route_matrix(db, poi_ids, mode=mode, coords=coords)


# ---------------- 求解 / 校验 ----------------

def solve_itinerary(db: Session, slots: SlotsIn, *, persist: bool = False) -> dict:
    """求解并返回 detail；persist=False 时不落库，由编排层在 PERSIST 阶段落库。"""
    _it, detail = svc.generate_itinerary(
        db, slots, slots.locale, owner={"user_id": None, "guest_id": None}, persist=persist,
    )
    return detail


def validate_itinerary(db: Session, plan: dict, slots: SlotsIn) -> dict:
    return svc.run_validate(plan, slots, db)


def list_conflict_options(db: Session, slots: SlotsIn, reason: str = "infeasible") -> list[dict]:
    candidates = svc.current_candidates(db, slots)
    if slots.origin is None:
        return []
    coords = svc._coords_of(candidates, slots.origin)
    matrix = svc.build_matrix(db, coords, [c.poi.id for c in candidates])
    return svc.conflict_options(db, slots, candidates, coords, matrix, reason)


# ---------------- 解释 / 翻译 ----------------

def render_explanation(db: Session, plan: dict, slots: SlotsIn, locale: str) -> dict:
    """受控模板渲染解释文本；数字全部由 plan 注入。返回 {text, citations}。"""
    from app.agent.prompts import templates

    stops = sum(len(d.get("stops", [])) for d in plan.get("days", []))
    text = templates.render("explain.summary", locale, days=len(plan.get("days", [])), stops=stops)
    day_lines = []
    for day in plan.get("days", []):
        names = " → ".join(
            (s.get("name_zh") if locale == "zh-CN" else s.get("name_vi") or s.get("name_en") or s.get("name_zh"))
            for s in day.get("stops", [])
        )
        day_lines.append(templates.render("explain.day", locale, n=day.get("day_index"), names=names,
                                          count=len(day.get("stops", []))))
    if day_lines:
        text = text + " " + "; ".join(day_lines) + "."
    status = "validated"
    for day in plan.get("days", []):
        for stop in day.get("stops", []):
            if (stop.get("travel") or {}).get("estimated"):
                status = "unverified"
                break
        if status == "unverified":
            break
    text = text + " " + templates.render(f"explain.trust.{status}", locale)
    return {"text": text, "citations": []}


async def translate_fact(db: Session, fact_id: int, locale: str) -> dict:
    return await translate.translate_fact(db, fact_id, locale)


# ---------------- 记忆 ----------------

def recall_memory(db: Session, user_id: int, keywords: list[str], limit: int = 5) -> list[dict]:
    rows = db.query(UserMemory).filter(UserMemory.user_id == user_id).order_by(UserMemory.id.desc()).limit(limit).all()
    return [{"id": m.id, "kind": m.kind, "content_md": m.content_md, "tags": m.tags or []} for m in rows]


def save_memory(db: Session, user_id: int, summary: str, tags: list[str] | None = None,
                evidence_message_ids: list[int] | None = None, days: int = 7) -> bool:
    from datetime import datetime, timedelta, timezone

    user = db.get(User, user_id)
    if user is None or not user.memory_enabled:
        return False
    db.add(UserMemory(
        user_id=user_id, kind="preference", content_md=summary, tags=tags or [],
        evidence_message_ids=evidence_message_ids or [], expires_at=datetime.now(timezone.utc) + timedelta(days=days),
    ))
    db.flush()
    return True


# ---------------- 注册表 ----------------

TOOLS = {
    "search_facts": search_facts,
    "get_poi": get_poi,
    "get_route_matrix": get_route_matrix,
    "solve_itinerary": solve_itinerary,
    "validate_itinerary": validate_itinerary,
    "render_explanation": render_explanation,
    "translate_fact": translate_fact,
    "list_conflict_options": list_conflict_options,
    "recall_memory": recall_memory,
    "save_memory": save_memory,
}


def get_tool(name: str):
    return TOOLS.get(name)
