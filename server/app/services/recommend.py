"""结构化推荐（首页五入口的「景点 / 文化 / 住宿 / 美食」）。

硬约束（提示词 §5.2）
--------------------
- **事实只来自数据库**：门票与营业时间一律取 `fact_records`（category=ticket / hours），
  取不到就是 `None`，由前端显示「暂无公开数据」。**不允许模型生成**。
- **不走求解器**：不产生 `itinerary`，不消耗求解资源。
- **不出处不罢休**：每条事实带 `fact_id` 与来源标题/链接（复用 ledger.citation_payload）。

为什么推荐也要查 pois 而不是直接读前端 JSON
------------------------------------------
前端 `web/src/data/scenic/*.json` 的 688 条台账是**浏览页数据**，没有进 `fact_records`，
也没有出处链路。直接读它会让推荐流成为唯一绕过台账与校验器的模块（违反「每条事实带出处」）。
本模块只认 `pois` + `fact_records`：导入脚本（import_scenic_cities.py / import_pois.py）
把数据灌进来之后，推荐流与排程共用同一份事实。

scope 取值与前端 `entryActions[].scope`、IntentRouter._recommend_scope 一致。
"""
from __future__ import annotations

from typing import Any

from sqlalchemy import case
from sqlalchemy.orm import Session

from app.facts import ledger
from app.models import FactRecord, Poi

#: 每个范围默认推荐几条（首页入口要的是「最热门几个」，不是全量清单）。
#:
#: 从 6 降到 3：用户反馈"不要一个超级长的景点词条让用户选择"。
#: 6 条 × 每条 4 行事实（开放时间/门票/地址/出处）在手机上是一屏长文，
#: 把真正要问的问题（去哪个城市）淹没了。3 条足够给出方向感，
#: 细节交给「查看开放时间与门票」折叠区。
DEFAULT_LIMIT = 3

#: scope → 台账主题（pois.theme）。文化入口只推历史人文类。
#: 取值与 web/src/data/scenic/index.ts 的 ScenicCategory 一致。
#: sights 不限主题；culture 只推历史人文（含红色/非遗类旧址）。
SCOPE_THEMES: dict[str, tuple[str, ...]] = {
    "sights": (),                      # 空 = 不限主题
    "culture": ("历史人文", "红色"),
    "food": (),
    "lodging": (),
}

#: scope → POI 类别。food 已有专门 POI（`import_food_pois.py` 导入高德餐饮，
#: 只取评分 ≥4.5 且有可解析营业时间的）；lodging 是**区域级建议**，走
#: `services/lodging.py` 实时查询，库里没有 hotel POI，所以返回不可用原因而不是拿景区顶替。
SCOPE_CATEGORIES: dict[str, tuple[str, ...]] = {
    "sights": ("scenic",),
    "culture": ("scenic",),
    "food": ("food",),
    "lodging": (),
}


def _as_float(value: object) -> float | None:
    """把可能是 Decimal/str/None 的评分安全转成 float；无法转换返回 None（不猜）。"""
    if value is None:
        return None
    try:
        return float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


def _facts_by_category(facts: list[FactRecord], category: str) -> list[FactRecord]:
    return [f for f in facts if f.category == category and f.status == "active"]


def _answer_text(facts: list[FactRecord]) -> str | None:
    """把同类别事实压成一句可展示的文本；没有就返回 None（不编造）。"""
    usable = [f for f in facts if (f.answer_text or "").strip()]
    if not usable:
        return None
    # 多口径并列时取 hard 优先，其次按 id 稳定排序，避免每次顺序抖动
    usable.sort(key=lambda f: (f.constraint_grade != "hard", f.id))
    return usable[0].answer_text


def _open_close(facts: list[FactRecord]) -> tuple[str | None, str | None]:
    """从 hours 事实里取 (open, close)。只有 answer_text 而无结构化窗口时返回 (None, None)，
    由上层展示文本——不猜时间。"""
    for f in sorted(facts, key=lambda x: (x.constraint_grade != "hard", x.id)):
        value = f.answer_value or {}
        if value.get("all_day"):
            return "00:00", "24:00"
        windows = value.get("windows")
        if windows:
            first = windows[0]
            return first.get("open"), first.get("close")
        if value.get("open") and value.get("close"):
            return str(value["open"]), str(value["close"])
    return None, None


def recommend(
    db: Session,
    *,
    scope: str = "sights",
    city: str | None = None,
    limit: int = DEFAULT_LIMIT,
    locale: str = "zh-CN",
) -> dict[str, Any]:
    """按范围与城市给出结构化推荐。

    返回 `{"scope", "city", "items": [...], "unavailable_reason"?}`。
    `items[i]` 的 `open_hours` / `ticket` 为 None 时表示「暂无公开数据」——
    前端必须如实显示，不允许用占位文案冒充事实。
    """
    if db is None:
        return {"scope": scope, "city": city, "items": [], "unavailable_reason": "NO_DB"}

    cats = SCOPE_CATEGORIES.get(scope, ("scenic",))
    if not cats:
        # 住宿是区域级建议（services/lodging.py 实时查高德），库里没有 hotel POI：
        # 如实返回空 + 原因，绝不拿景区顶替成「酒店」。
        return {"scope": scope, "city": city, "items": [],
                "unavailable_reason": f"NO_{scope.upper()}_DATA"}

    themes = SCOPE_THEMES.get(scope, ())
    q = db.query(Poi).filter(Poi.status == "active", Poi.category.in_(cats))
    if city:
        # city 为空的旧数据（早期 8 条阳朔 POI）不过滤掉，避免单城推荐变成空列表
        q = q.filter((Poi.city == city) | (Poi.city.is_(None)))
    if themes:
        theme_col = getattr(Poi, "theme", None)
        if theme_col is not None:
            q = q.filter(theme_col.in_(themes))
    # 排序：
    # - 景点/文化：有 A 级等级的优先（5A > 4A > 3A > 2A > 无），否则早期 8 条阳朔 POI
    #   （id 最小、无 level/theme）永远占据前几名，688 条台账景区根本轮不到。
    # - 餐饮：按公开评分降序（没有 level），评分相同按 id 稳定排序。
    if scope == "food":
        q = q.order_by(Poi.rating.desc().nullslast(), Poi.id)
    else:
        level_rank = case(
            (Poi.level == "5A", 0), (Poi.level == "4A", 1),
            (Poi.level == "3A", 2), (Poi.level == "2A", 3),
            else_=9,
        )
        q = q.order_by(level_rank, Poi.id)
    pois = q.limit(limit * 8).all()

    if not pois:
        return {"scope": scope, "city": city, "items": [], "unavailable_reason": "NO_POI"}

    facts_map = ledger.load_facts(db, poi_ids={p.id for p in pois})
    items: list[dict[str, Any]] = []
    for p in pois:
        facts = facts_map.get(p.id, [])
        hours = _facts_by_category(facts, "hours")
        tickets = _facts_by_category(facts, "ticket")
        open_at, close_at = _open_close(hours)
        cited = hours + tickets
        items.append({
            "poi_id": p.id,
            "name": p.name_zh,
            "name_en": p.name_en,
            "name_vi": p.name_vi,
            "level": getattr(p, "level", None),
            "theme": getattr(p, "theme", None),
            # 餐饮用公开评分代替 A 级等级（前端按 score 渲染星级 / 分数）
            "rating": _as_float(getattr(p, "rating", None)),
            "category": p.category,
            "address": p.address_zh,
            "city": getattr(p, "city", None),
            # 事实层：取不到就是 None，前端显示「暂无公开数据」
            "open_hours": _answer_text(hours),
            "open_at": open_at,
            "close_at": close_at,
            "ticket": _answer_text(tickets),
            "citations": ledger.citation_payload(db, cited, locale),
        })
        if len(items) >= limit:
            break

    return {"scope": scope, "city": city, "items": items}
