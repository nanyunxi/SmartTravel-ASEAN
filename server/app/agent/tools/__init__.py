"""智能体工具层（设计文档 §5.3）。

10 个工具的确定性实现；参数 schema 校验，缺失回 SLOT_CHECK 补问。
所有数字由 solver / fact_records 产生，工具不产出数字。
"""
from __future__ import annotations

from sqlalchemy.orm import Session

from app.agent.tools.scope_guard import GuardResult, ScopeGuard, TravelScope
from app.facts import search, translate
from app.integrations import amap
from app.models import Poi, User, UserMemory
from app.schemas.slots import SlotsIn
from app.services import itinerary as svc

__all__ = [
    "search_facts", "get_poi", "get_route_matrix", "solve_itinerary", "validate_itinerary",
    "render_explanation", "translate_fact", "list_conflict_options", "recall_memory", "save_memory",
    "TOOLS", "get_tool", "ScopeGuard", "TravelScope", "GuardResult",
]


# ---------------- 检索 / POI ----------------

def search_facts(db: Session, *, category: str | None = None, poi_id: int | None = None,
                 keywords: str | None = None, limit: int = 50) -> list[dict]:
    return search.as_search_dicts(search.search_facts(db, category=category, poi_id=poi_id, keyword=keywords, limit=limit))


def _pick_best_name_match(candidates: list[Poi], name: str) -> Poi | None:
    """从名称候选里挑最贴近用户说法的那个；**挑不出可信的就返回 None**。

    为什么需要：原实现 `ilike('%桂林%').first()` 会把用户说的「从桂林出发」
    解析成「桂林市兴安县红军长征突破湘江烈士纪念碑园景区」——名称里含「桂林」的
    第一条记录。出发地猜错会让首段耗时、末班值、预算全部错位，
    而校验器会用同一个错误值校验通过（自洽但错误）。

    判据（从严到宽，**只接受高置信匹配**）：
    1. 完全相等（「桂林」==「桂林」）
    2. 去掉行政后缀后相等（「桂林市」vs「桂林」）
    3. 以用户说法开头且只多出站点后缀（「桂林北站」以「桂林」开头，多 2 字）

    不满足以上任何一条 → 返回 None。宁可不填（由前端候选卡让用户点选），
    也不猜一个具体景区当出发地——数据库里目前没有城市级 POI，
    「桂林」若走模糊匹配必然落到某个景区上。
    """
    if not candidates:
        return None
    key = (name or "").strip()
    if not key:
        return None

    # 1) 完全相等
    for p in candidates:
        if p.name_zh.strip() == key:
            return p

    # 2) 去掉行政后缀后相等（「桂林市」vs「桂林」）
    def strip_suffix(s: str) -> str:
        for suf in ("市", "县", "区", "镇"):
            if s.endswith(suf) and len(s) > len(suf):
                s = s[: -len(suf)]
        return s

    key_base = strip_suffix(key)
    for p in candidates:
        if strip_suffix(p.name_zh.strip()) == key_base:
            return p

    # 3) 以用户说法开头，且只多出站点类后缀（「桂林北站」「桂林站」）
    station_suffixes = ("站", "东站", "西站", "南站", "北站", "客运站", "机场")
    for p in candidates:
        n = p.name_zh.strip()
        if n.startswith(key) and n[len(key):] in station_suffixes:
            return p

    # 高置信匹配失败：返回 None，交给前端候选卡（不猜具体景区）
    return None


def get_poi(db: Session, poi_id: int | None = None, name: str | None = None) -> dict | None:
    if db is None:
        return None
    if poi_id is not None:
        p = db.get(Poi, poi_id)
    elif name:
        candidates = db.query(Poi).filter(
            Poi.name_zh.ilike(f"%{name}%"), Poi.status == "active"
        ).all()
        p = _pick_best_name_match(candidates, name)
    else:
        p = None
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

#: 交通方式 → 各语种的用户可读说法（不给用户看 walking/rail 这种内部码）。
_MODE_LABELS: dict[str, dict[str, str]] = {
    "walking": {"zh-CN": "步行", "en": "on foot", "vi-VN": "đi bộ", "th-TH": "เดิน"},
    "transit": {"zh-CN": "乘车", "en": "by public transport", "vi-VN": "đi xe", "th-TH": "โดยสารรถ"},
    "rail": {"zh-CN": "乘高铁/动车", "en": "by rail", "vi-VN": "tàu cao tốc", "th-TH": "รถไฟ"},
    "driving": {"zh-CN": "打车/自驾", "en": "by car", "vi-VN": "đi xe hơi", "th-TH": "รถยนต์"},
}


def _mode_label(mode: str | None, locale: str) -> str:
    """把内部交通码翻成用户可读说法；未知方式按"乘车"兜底。"""
    row = _MODE_LABELS.get(str(mode or "transit"), _MODE_LABELS["transit"])
    return row.get(locale, row["zh-CN"])


def render_explanation(db: Session, plan: dict, slots: SlotsIn, locale: str, status: str | None = None) -> dict:
    """受控模板渲染解释文本；数字全部由 plan 注入。返回 {text, citations}。

    `status` 由调用方传入（`generate_itinerary` 已算好并写库的 `itinerary.status`）。
    传了就直接用——本函数此前自己按「有没有 estimated 段」重算 status，既看不见
    `reference_based_stops`（与 `status_from_report` 口径不一致），也会把 0 站行程
    判成 `validated`，渲染出「所有时段均有官方硬依据」。不传时退回旧逻辑，向后兼容。
    """
    from app.agent.prompts import templates

    # 站点计数不含"用餐占位"：那是时间预留，不是景点（否则「共 5 站」会把午餐算成景点）
    stops = sum(1 for d in plan.get("days", []) for s in d.get("stops", [])
                if s.get("category") != "meal")
    text = templates.render("explain.summary", locale, days=len(plan.get("days", [])), stops=stops)
    day_lines = []
    for day in plan.get("days", []):
        day_stops = day.get("stops", [])
        names = " → ".join(
            (s.get("name_zh") if locale == "zh-CN" else s.get("name_vi") or s.get("name_en") or s.get("name_zh"))
            for s in day_stops
        )
        count = len([s for s in day_stops if s.get("category") != "meal"])
        start_name = day.get("day_start") or ""
        end_name = day.get("day_end") or ""
        # 闭环/过渡日：把"从哪出发、到哪收尾"写进日报，用户一眼看懂动线
        # （公开行程报告的通行写法：Day1 桂林市区，住桂林 → Day2 桂林→阳朔，住阳朔）。
        if day.get("transition") and start_name and end_name:
            day_lines.append(templates.render("explain.day.transition", locale, n=day.get("day_index"),
                                              start=start_name, end=end_name, names=names, count=count))
        elif day.get("loop") and start_name and end_name:
            day_lines.append(templates.render("explain.day.loop", locale, n=day.get("day_index"),
                                              start=start_name, end=end_name, names=names, count=count))
        else:
            day_lines.append(templates.render("explain.day", locale, n=day.get("day_index"), names=names,
                                              count=count))
    if day_lines:
        text = text + " " + "; ".join(day_lines) + "."
    # 返程段：让"从哪开始就到哪结束"有可见证据（用户不用自己琢磨怎么回去）
    return_lines = []
    for day in plan.get("days", []):
        leg = day.get("return_leg")
        if not leg:
            continue
        key = "explain.return_leg.transition" if day.get("transition") else "explain.return_leg"
        return_lines.append(templates.render(
            key, locale, to=leg.get("to_zh", ""),
            mode=_mode_label(leg.get("mode"), locale), minutes=leg.get("minutes", 0)))
    if return_lines:
        text = text + " " + " ".join(return_lines)
    if status is None:
        status = "validated"
        for day in plan.get("days", []):
            for stop in day.get("stops", []):
                if (stop.get("travel") or {}).get("estimated"):
                    status = "unverified"
                    break
            if status == "unverified":
                break
    # 0 站行程没有"时段"可言：不渲染任何信任背书，改用 explain.trust.empty 说明该怎么调整。
    # status_from_report 产出的是 `reference_based`，而模板 key 是 `explain.trust.reference`：
    # 不映射的话这里会渲染成 "(details could not be generated)"（口径不一致的可见症状）。
    trust_key = (
        "explain.trust.empty" if stops == 0
        else "explain.trust.reference" if status == "reference_based"
        else f"explain.trust.{status}"
    )
    text = text + " " + templates.render(trust_key, locale)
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
