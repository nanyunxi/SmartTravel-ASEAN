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

from sqlalchemy import case, func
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
    #: city：按城市聚合，主题不参与过滤（聚合成推荐理由，见 _city_items）
    "city": (),
}

#: scope → POI 类别。food 已有专门 POI（`import_food_pois.py` 导入高德餐饮，
#: 只取评分 ≥4.5 且有可解析营业时间的）；lodging 是**区域级建议**，走
#: `services/lodging.py` 实时查询，库里没有 hotel POI，所以返回不可用原因而不是拿景区顶替。
SCOPE_CATEGORIES: dict[str, tuple[str, ...]] = {
    "sights": ("scenic",),
    "culture": ("scenic",),
    "food": ("food",),
    "lodging": (),
    #: city：城市维度只统计景区（餐饮/住宿不构成"这个城市值不值得去"的主因）
    "city": ("scenic",),
}

#: 城市聚合的最小 POI 数：少于这个数不足以支撑"推荐去这个城市"。
#: 实测 595 个 active POI 分布在 14 个城市，最少的防城港 21 个；
#: 取 5 是为了容忍后续数据裁剪，同时排除只有 1–2 个点的城市。
CITY_MIN_POIS = 5

#: 等级权重（用于城市排序）：5A 权重最高。
_LEVEL_WEIGHT = {"5A": 5, "4A": 4, "3A": 3, "2A": 2}


# ---------------------------------------------------------------- 通用聚合
#
# 2026-12-22 重构：把「按城市推荐」抽象成「按任意维度分组聚合」。
#
# 为什么这么做：原先每加一个推荐维度（城市→国家→主题→等级）都要改三处
# （SCOPE_* 表、专用 _xxx_items 函数、recommend 里的 if 分支）。
# 实测「推荐去什么城市」出问题时，正是这个结构逼出了"补一个问法"的做法。
#
# 现在：维度登记在 AGG_DIMENSIONS 里，值从库中自动发现，
# 排序/理由/代表项全部由通用逻辑产出。新增维度只加一行配置。

#: 聚合维度注册表：scope 名 → 维度描述。
#:
#: 字段说明
#: --------
#: - `field`    : Poi 上的字段名（用于 group_by）
#: - `min_group`: 该组最少 POI 数（少于它不足以支撑"推荐去这里"）
#: - `label`    : 中文名（用于拼接推荐理由，如「3 个城市」）
#: - `categories`: 只统计哪些 POI 类别（None = 全部）
#: - `suffix`   : 分组值的中文单位后缀（如「市」→「桂林市」已是全名，故留空）
AGG_DIMENSIONS: dict[str, dict[str, Any]] = {
    "city": {
        "field": "city",
        "min_group": CITY_MIN_POIS,
        "label": "城市",
        "categories": ("scenic",),
    },
    "theme": {
        # 主题维度：「推荐什么主题的景点」。min_group 取 8：
        # 实测主题分布里「红色」只有 6 个点，太少不足以作为一个推荐方向。
        "field": "theme",
        "min_group": 8,
        "label": "主题",
        "categories": ("scenic",),
        # 「其他」是兜底脏类别，不是可推荐的主题——
        # 推荐「其他」等于告诉用户"我也不知道这些是什么"。
        "exclude": ("其他",),
    },
    "level": {
        # 等级维度：「推荐 5A 景区」。每组天然较大，min_group 取 3。
        "field": "level",
        "min_group": 3,
        "label": "等级",
        "categories": ("scenic",),
    },
}

#: 等级维度的固定排序（高等级优先）；其它维度按指标排序。
_LEVEL_ORDER = ("5A", "4A", "3A", "2A")


def available_dimensions(db: Session) -> dict[str, list[str]]:
    """查库发现每个聚合维度**实际有哪些值**（数据驱动，不硬编码）。

    用途：让调用方/前端知道「现在能按哪些城市推荐」，
    而不是在代码里写死 14 个城市名——数据变了不用改代码。

    Returns:
        `{"city": ["桂林市", ...], "theme": ["自然山水", ...], "level": ["5A", ...]}`
    """
    out: dict[str, list[str]] = {}
    if db is None:
        return out
    for name, cfg in AGG_DIMENSIONS.items():
        field = getattr(Poi, cfg["field"], None)
        if field is None:
            continue
        q = db.query(field).filter(
            Poi.status == "active",
            field.isnot(None),
            field != "",
        )
        cats = cfg.get("categories")
        if cats:
            q = q.filter(Poi.category.in_(cats))
        excludes = tuple(cfg.get("exclude") or ())
        if excludes:
            q = q.filter(field.notin_(excludes))
        vals = sorted({r[0] for r in q.all() if r[0]})
        if vals:
            out[name] = vals
    return out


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


def _group_reason(name: str, label: str, pois: list[Poi]) -> str:
    """由聚合数据生成一句可解释的推荐理由（**不调模型**，纯统计）。

    为什么不用 LLM：这是「有多少个 5A/4A、以什么主题为主」的确定性统计，
    模型只会把它说得更花哨，还可能编出不存在的数字。项目铁律是
    「LLM 不产出数字」——这里每个数字都能在 pois 表里核对。

    例：「桂林市：2 个 5A，25 个 4A，以自然山水为主」
    """
    counts: dict[str, int] = {}
    themes: dict[str, int] = {}
    for p in pois:
        lv = getattr(p, "level", None)
        if lv in _LEVEL_WEIGHT:
            counts[lv] = counts.get(lv, 0) + 1
        th = getattr(p, "theme", None)
        if th and th != "其他":
            themes[th] = themes.get(th, 0) + 1

    parts: list[str] = []
    for lv in ("5A", "4A", "3A"):
        if counts.get(lv):
            parts.append(f"{counts[lv]} 个 {lv}")
    # 主题维度自身就是主题，不再重复说"以 X 为主"（否则「自然山水：以自然山水为主」）
    if themes and label != "主题":
        top = sorted(themes.items(), key=lambda kv: (-kv[1], kv[0]))[:2]
        parts.append("以" + "、".join(t for t, _ in top) + "为主")
    if not parts:
        # 无等级无主题（早期数据）：只报数量，不编造特色
        parts.append(f"{len(pois)} 个景区")
    return f"{name}：" + "，".join(parts)


def _agg_items(
    db: Session, *, dim: str, limit: int, locale: str,
) -> list[dict[str, Any]]:
    """通用分组聚合：按 `AGG_DIMENSIONS[dim]` 指定的字段分组，产出推荐候选。

    聚合维度（全部来自 pois 表，可核对）：
    - 组内 POI 数量、5A/4A 数量、公开评分均值、主题分布
    - 代表景点（组内等级最高的 2 个，带门票/开放时间事实与出处）

    排序规则：
    - `level` 维度：按等级固定顺序（5A→4A→3A→2A）；
    - 其它维度：5A 数 → 4A 数 → 均分 → POI 数。
      为什么 5A 优先于均分：均分在小样本上抖动大（3 个点全是 4.8 分就能排第一），
      而「有几个 5A」是用户判断分量的硬指标。
    """
    cfg = AGG_DIMENSIONS.get(dim)
    if not cfg:
        return []
    field = getattr(Poi, cfg["field"], None)
    if field is None:
        return []
    cats = cfg.get("categories") or ()
    min_group = int(cfg.get("min_group") or 1)
    label = str(cfg.get("label") or dim)

    base_filters = [Poi.status == "active", field.isnot(None), field != ""]
    if cats:
        base_filters.append(Poi.category.in_(cats))
    excludes = tuple(cfg.get("exclude") or ())
    if excludes:
        base_filters.append(field.notin_(excludes))

    rows = (
        db.query(
            field.label("grp"),
            func.count(Poi.id).label("n"),
            func.sum(case((Poi.level == "5A", 1), else_=0)).label("a5"),
            func.sum(case((Poi.level == "4A", 1), else_=0)).label("a4"),
            func.avg(Poi.rating).label("avg_rating"),
        )
        .filter(*base_filters)
        .group_by(field)
        .having(func.count(Poi.id) >= min_group)
        .all()
    )
    if not rows:
        return []

    def _key(r: Any) -> tuple:
        if dim == "level":
            # 等级维度按固定顺序，未知等级排最后
            try:
                return (_LEVEL_ORDER.index(r.grp), 0)
            except ValueError:
                return (len(_LEVEL_ORDER), 0)
        avg = _as_float(r.avg_rating)
        return (-(r.a5 or 0), -(r.a4 or 0),
                -(avg if avg is not None else 0), -(r.n or 0), str(r.grp))

    ranked = sorted(rows, key=_key)[:limit]

    # 一次取出这些组的全部 POI（算主题分布 + 选代表景点）
    groups = [r.grp for r in ranked]
    all_pois = (
        db.query(Poi)
        .filter(*base_filters, field.in_(groups))
        .all()
    )
    by_group: dict[str, list[Poi]] = {}
    for p in all_pois:
        key = getattr(p, cfg["field"], None)
        if key:
            by_group.setdefault(key, []).append(p)

    items: list[dict[str, Any]] = []
    for r in ranked:
        pois = by_group.get(r.grp, [])
        if not pois:
            continue
        reps = sorted(
            pois,
            key=lambda p: (-_LEVEL_WEIGHT.get(getattr(p, "level", None) or "", 0), p.id),
        )[:2]
        facts_map = ledger.load_facts(db, poi_ids={p.id for p in reps})
        rep_payload = []
        cited: list[FactRecord] = []
        for p in reps:
            facts = facts_map.get(p.id, [])
            hours = _facts_by_category(facts, "hours")
            tickets = _facts_by_category(facts, "ticket")
            cited.extend(hours + tickets)
            open_at, close_at = _open_close(hours)
            rep_payload.append({
                "poi_id": p.id,
                "name": p.name_zh,
                "name_en": p.name_en,
                "name_vi": p.name_vi,
                "level": getattr(p, "level", None),
                "theme": getattr(p, "theme", None),
                "open_hours": _answer_text(hours),
                "open_at": open_at,
                "close_at": close_at,
                "ticket": _answer_text(tickets),
            })

        avg = _as_float(r.avg_rating)
        items.append({
            # 复用 items 结构：前端按 poi_id 渲染卡片，聚合卡用 group 值作标识
            "poi_id": None,
            "city": r.grp if dim == "city" else None,
            "name": str(r.grp),
            "name_en": str(r.grp),
            "name_vi": str(r.grp),
            "group": str(r.grp),
            "group_dim": dim,
            "poi_count": int(r.n or 0),
            "level_5a": int(r.a5 or 0),
            "level_4a": int(r.a4 or 0),
            "rating": round(avg, 2) if avg is not None else None,
            "reason": _group_reason(str(r.grp), label, pois),
            "representative": rep_payload,
            "category": dim,
            "citations": ledger.citation_payload(db, cited, locale),
        })
    return items


def _city_items(db: Session, *, limit: int, locale: str) -> list[dict[str, Any]]:
    """按城市聚合（`_agg_items` 的薄封装，保留旧调用点）。"""
    return _agg_items(db, dim="city", limit=limit, locale=locale)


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

    # 聚合维度（city / theme / level）：统一走 _agg_items，新增维度只加配置
    if scope in AGG_DIMENSIONS:
        items = _agg_items(db, dim=scope, limit=limit, locale=locale)
        if not items:
            return {"scope": scope, "city": city, "items": [],
                    "unavailable_reason": f"NO_{scope.upper()}_DATA"}
        return {"scope": scope, "city": city, "items": items}

    cats = SCOPE_CATEGORIES.get(scope, ("scenic",))
    if not cats:
        # 住宿是区域级建议（services/lodging.py 实时查高德），库里没有 hotel POI：
        # 如实返回空 + 原因，绝不拿景区顶替成「酒店」。
        return {"scope": scope, "city": city, "items": [],
                "unavailable_reason": f"NO_{scope.upper()}_DATA"}

    themes = SCOPE_THEMES.get(scope, ())
    q = db.query(Poi).filter(Poi.status == "active", Poi.category.in_(cats))
    if city:
        # city 为空的旧数据（早期 8 条阳朔 POI）不过滤掉，避免单城推荐变成空列表。
        #
        # **同时匹配 district**（2026-12-22 补）：用户说「阳朔有什么景点」时
        # 抽出来的限定词是「阳朔」，而库里的存储是 city='桂林市' + district='阳朔县'。
        # 只比 city 会命中整个桂林市（72 个点），不是用户要的阳朔（16 个点）。
        # 用 LIKE 是因为 district 有「龙胜各族自治县」「融水苗族自治县」这类全称。
        base = city.rstrip("市县区")
        q = q.filter(
            (Poi.city == city)
            | (Poi.city.is_(None))
            | (Poi.district.like(f"{base}%"))
        )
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
