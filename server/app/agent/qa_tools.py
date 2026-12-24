"""问答轨工具注册表与统一执行入口（改造任务 2 / 5）。

每个工具返回统一结构 `Answer`，统一结构化日志（tool / args / ms / hit_count /
result_source，供任务 8 的 trace 消费），内部异常一律吞掉返回 None——
**问答问题不允许把规划主链带崩**。
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.facts import cached as cached_facts, ledger, search as search_mod
from app.integrations import weather as weather_mod, web_search as search_mod_web
from app.models import FactRecord, Poi

logger = logging.getLogger("zhiyou.agent.qa_tools")


@dataclass
class Answer:
    text: str
    citations: list[str] = field(default_factory=list)
    source: str = ""
    fresh_at: datetime | None = None
    #: 任务 8 用：答案来源标记与缓存标记（放字段里，不改 SSE 事件契约）。
    answer_source: str = ""
    cache_hit: bool = False


#: 路由工具名 → 台账 category（硬过滤用，问票价只查 ticket）。
_FACT_CATEGORY = {
    "fact_hours": "hours",
    "fact_ticket": "ticket",
    "fact_taboo": "taboo",
    "fact_transfer": "transfer",
}

#: POI 名 → 一句理由（只描述台账已记录的事实，不编造体验）。
_POI_REASON = {
    "西街": "阳朔最热闹的街区，夜里逛吃方便。",
    "兴坪": "漓江精华段所在，二十元人民币背景就在附近。",
    "遇龙河": "竹筏漂流热门，适合慢节奏山水游。",
    "世外桃源": "兼具田园与民俗，适合带老人小孩。",
    "如意峰": "索道登高看喀斯特峰林，视角开阔。",
    "相公山": "日出摄影机位，需早起且确认天气。",
}


_POI_SUFFIXES = ("风景名胜区", "风景旅游区", "生态旅游区", "旅游度假区", "风景区", "旅游区", "景区", "景点")


def _pick_poi(rows: list[Poi], name: str) -> Poi | None:
    """从候选 POI 里挑出用户说的那个。**挑不出就返回 None（不猜）**。

    判据从严到宽：完全相等 → 去掉「…景区」后缀相等 → 用户说的词（≥3 字）出现在
    名称里。最后一条是「独秀峰」对上「…独秀峰-王城景区」的关键，
    但要求 ≥3 字，避免「桂林」这种通用词把整城景点全拉进来。
    """
    key = (name or "").strip()
    if not key:
        return None
    for p in rows:
        if p.name_zh.strip() == key:
            return p
    base = key
    for suf in _POI_SUFFIXES:
        if base.endswith(suf) and len(base) > len(suf):
            base = base[: -len(suf)]
    for p in rows:
        n = p.name_zh.strip()
        if n == base:
            return p
        for suf in _POI_SUFFIXES:
            if n.endswith(suf) and n[: -len(suf)] == base:
                return p
    if len(base) >= 3:
        for p in rows:
            if base in p.name_zh:
                return p
    return None


def _resolve_poi_id(db: Session, hint: str, text: str) -> int | None:
    """把「用户说的景点」解析成 poi_id。长词优先，挑不准返回 None。

    为什么必须这样：先前只拿关键词在 fact_records 文本里搜，问「独秀峰几点开门」
    会退化用目的地「桂林」当关键词 → 命中全城 16 条营业时间 → 取第一条，
    于是把「古东瀑布 8:30-17:00」当成独秀峰的答案（实测张冠李戴）。
    台账的事实是靠 poi_id 关联的，所以必须先定位 POI，再用 poi_id 取事实。
    """
    if db is None:
        return None
    names: list[str] = []
    hint = (hint or "").strip()
    if hint:
        names.append(hint)
    for tok in search_mod.tokenize(text or ""):
        tok = tok.strip()
        if len(tok) >= 2:
            names.append(tok)
    for name in sorted(set(names), key=len, reverse=True):
        try:
            rows = db.query(Poi).filter(
                Poi.status == "active", Poi.name_zh.ilike(f"%{name}%")
            ).limit(5).all()
        except Exception:
            return None
        hit = _pick_poi(rows, name)
        if hit is not None:
            return hit.id
    return None


def _vector_fallback(
    db: Session, query: str, locale: str, category: str,
) -> list[tuple[Any, float]]:
    """POI 名解析不到时，用向量召回补跨语言检索。

    背景（实测）：越南语/泰语提问时 `_resolve_poi_id` 完全对不上中文 POI 名，
    原先直接返回 None → 用户得到"查不到"。但台账里其实有答案，只是**词法跨不过语言**。

    **2026-12-20 改为复用 `vector.hybrid_search`**（此前这里重复实现了一遍
    召回+精排，而 `hybrid_search` 的 docstring 自称"主链路应该调用的入口"却无人调用）。
    复用后：
    - 硬过滤（查询提到的 POI / 明确类别）由 `hybrid_search` 统一负责；
    - 本函数只做两件它不做的：**按工具的 category 再收窄**、**收敛护栏**。

    纪律：
    - 只保留**该 category** 的事实（问票价不该答出禁忌）；
    - 向量不可用 / 无结果 → 返回空，调用方按"查不到"处理（不编造）。
    """
    try:
        from app.facts import vector as vector_mod

        hits = vector_mod.hybrid_search(
            db, query, top_n=20, limit=20, locale=locale)
    except Exception as exc:  # 向量是增强，失败不影响主链
        logger.warning("vector_fallback_failed",
                       extra={"extra_fields": {"err": str(exc)}})
        return []
    if not hits:
        return []
    ids = [int(h["id"]) for h in hits if h.get("id")]
    if not ids:
        return []
    try:
        rows = (
            db.query(FactRecord)
            .filter(FactRecord.id.in_(ids),
                    FactRecord.category == category,
                    FactRecord.status == "active",
                    FactRecord.constraint_grade != "blocked")
            .all()
        )
    except Exception as exc:
        logger.warning("vector_fallback_query_failed",
                       extra={"extra_fields": {"err": str(exc)}})
        return []
    if not rows:
        return []
    # 复用既有三态打分做精排；跨语言时可能全 0 分，此时退回 `hybrid_search`
    # 给出的分数排序（那是"向量分 + 精排分"的合成结果，比纯 0 分有信息量）。
    ranked = search_mod.rank_facts(rows, query, min_score=0.0)
    if not ranked:
        score_of = {int(h["id"]): float(h.get("score") or 0.0) for h in hits}
        ranked = [(r, score_of.get(int(r.id), 0.0)) for r in rows]
    if not ranked:
        return []
    # 向量召回的固有风险：语义相近 ≠ 同一个景点。
    #
    # 实测（2026-12-19）：越南语问「西街门票」，向量 Top5 全是**南宁/北海**的景区
    # （分数 0.82–0.84，彼此差距 <0.02）——语义上都是"景区门票"，但不是用户问的那个。
    # 这种"高分但分散"的情况直接作答，比查不到更糟（用户会以为西街门票 65 元）。
    #
    # 判据：**Top 结果必须收敛在同一 POI**。收敛不了就如实返回空，
    # 由调用方说"查不到"——这是项目"宁可查不到也不答错"的一贯纪律。
    poi_ids = [int(r.poi_id) for r, _ in ranked if getattr(r, "poi_id", None) is not None]
    if poi_ids and len(set(poi_ids)) > 1:
        top_poi = poi_ids[0]
        # 只保留与 Top1 同 POI 的结果；若 Top1 只占少数，说明根本没收敛
        same = [(r, s) for r, s in ranked
                if getattr(r, "poi_id", None) == top_poi]
        if len(same) >= 2:
            return same
        logger.info("vector_fallback_not_converged",
                    extra={"extra_fields": {"pois": sorted(set(poi_ids)),
                                            "query": query[:40]}})
        return []
    return ranked


#: 开放日未知时的提示文案（四语）。**不得给出肯定结论**。
_CLOSED_DAYS_UNKNOWN: dict[str, str] = {
    "zh-CN": "（该景区具体闭园日无可靠来源，请以景区现场公示为准）",
    "en": " (Specific closing days for this site are unverified — please confirm on site.)",
    "vi-VN": " (Ngày đóng cửa cụ thể chưa có nguồn tin cậy, vui lòng xác nhận tại chỗ.)",
    "th-TH": " (ไม่พบแหล่งข้อมูลที่เชื่อถือได้เกี่ยวกับวันปิดทำการ กรุณาตรวจสอบที่หน้างาน)",
}

#: 需要附带该提示的事实类别：开放时间与门票（用户据此决定哪天去）。
_CLOSED_DAYS_SENSITIVE = frozenset({"hours", "ticket"})


def _closed_days_caveat(db: Session, rec: FactRecord, locale: str) -> str:
    """若该事实对应的 POI 开放日未知，返回提示文案（否则空串）。

    为什么需要：`closed_days=unknown` 表示"不知道哪天闭园"，不等于"每天都开"。
    直接答"08:00-17:00"会让用户以为周末也能去——博物馆类周一闭馆是常态。
    项目纪律是「无出处不输出」，开放日既然没有来源，就不能让用户默认它有。

    只在 hours/ticket 类事实追加：问别的（如禁忌）时提示闭园日是噪音。
    """
    if getattr(rec, "category", None) not in _CLOSED_DAYS_SENSITIVE:
        return ""
    poi_id = getattr(rec, "poi_id", None)
    if poi_id is None:
        return ""
    try:
        row = db.execute(
            text("select closed_days::text as cd from pois where id=:i"),
            {"i": poi_id},
        ).fetchone()
    except Exception:
        # **必须容错**：测试桩（`_FakeDB`）与 SQLite 都不支持 `::text` 语法，
        # 抛异常会让整条问答失败——提示只是附加信息，不该拖垮主流程。
        return ""
    if not row or (row[0] or "") != "unknown":
        return ""
    return _CLOSED_DAYS_UNKNOWN.get(locale, _CLOSED_DAYS_UNKNOWN["zh-CN"])


def _answer_by_fact(db: Session, tool: str, args: dict[str, Any], locale: str) -> Answer | None:
    """台账类工具：定位 POI → 取该点事实 → 打分/去重 → 答案缓存 → 出处。"""
    category = _FACT_CATEGORY[tool]
    poi_hint = str(args.get("poi") or "").strip()
    keyword = str(args.get("keyword") or poi_hint or "").strip()
    if not keyword and not poi_hint:
        return None

    def producer() -> dict[str, Any] | None:
        poi_id = _resolve_poi_id(db, poi_hint, keyword)
        if poi_id is not None:
            # 锁定到具体点位：只在该点的事实里选，杜绝张冠李戴。
            rows = db.query(FactRecord).filter(
                FactRecord.poi_id == poi_id,
                FactRecord.category == category,
                FactRecord.status == "active",
            ).all()
            ranked = search_mod.rank_facts(rows, keyword or poi_hint, min_score=0.0)
        else:
            # 定位不到具体点位（典型：跨语言提问，中文 POI 名对不上）→
            # 走**向量召回**兜底（2026-12-19 接入）。
            # 只在这一步用向量：已知 POI 时精确过滤永远优于语义相似；
            # 向量只在"词法完全对不上"时补跨语言这块短板。
            ranked = _vector_fallback(db, keyword or poi_hint, locale, category)
            if not ranked:
                # 向量也不可用 → 不做全库关键词兜底（会把别的景点答给用户）。
                return None
        if not ranked:
            return None
        rec, _score = ranked[0]
        text = (rec.answer_text or "").strip()
        if not text:
            return None
        # 出处只取 source_quote；无出处一律不输出。
        quote = (rec.source_quote or "").strip()
        if not quote:
            return None
        # 多条冲突口径：只报最高等级那条并注明「另有口径待核实」。
        if len(ranked) > 1 and any(r[0].conflict_group == rec.conflict_group for r in ranked[1:]):
            text += "（另有口径待核实）"
        # 开放日未知时**不得给出肯定结论**（2026-12-21 补）：
        # 回答开放时间/门票时，若该 POI 的 closed_days 是 unknown，
        # 必须提示「以现场公示为准」。全库仍有 214 条 scenic 的 closed_days
        # 是 unknown（无可核对来源，禁止编造），不能让用户以为"每天都开"。
        text += _closed_days_caveat(db, rec, locale)
        citations = [quote]
        payload = ledger.citation_payload(db, [rec], locale)
        source = payload[0].get("source_title") if payload else ""
        return {
            "text": text, "citations": citations, "source": source,
            "fresh_at": rec.fetched_at.isoformat() if rec.fetched_at else None,
            "answer_source": "fact_records",
        }

    # **缓存键必须带 category**（2026-12-19 修复的真实 bug）：
    # 原键是 `f"{keyword}|{poi_hint}"`，问「遇龙河」的 taboo 与 hours 用同一个键——
    # 先查的 taboo 结果被写进缓存，之后问开放时间/票价**全部命中这条 taboo**，
    # 表现为「问门票答出限乘人群」（实测：fact_hours/fact_ticket 都返回 taboo 文本）。
    # category 是区分"问的是哪类事实"的唯一维度，必须进键。
    payload, cache_hit = cached_facts.cached_answer(
        db, locale=locale, question=f"{category}|{keyword}|{poi_hint}", producer=producer)
    if not payload or not payload.get("text"):
        return None
    return Answer(
        text=payload["text"],
        citations=payload.get("citations") or [],
        source=payload.get("source") or "",
        fresh_at=datetime.fromisoformat(payload["fresh_at"]) if payload.get("fresh_at") else None,
        answer_source=payload.get("answer_source") or "fact_records",
        cache_hit=cache_hit or bool(payload.get("cache_hit")),
    )


def _fact_hours(db: Session, args: dict[str, Any], locale: str) -> Answer | None:
    return _answer_by_fact(db, "fact_hours", args, locale)


def _fact_ticket(db: Session, args: dict[str, Any], locale: str) -> Answer | None:
    return _answer_by_fact(db, "fact_ticket", args, locale)


def _fact_taboo(db: Session, args: dict[str, Any], locale: str) -> Answer | None:
    return _answer_by_fact(db, "fact_taboo", args, locale)


def _fact_transfer(db: Session, args: dict[str, Any], locale: str) -> Answer | None:
    return _answer_by_fact(db, "fact_transfer", args, locale)


def _weather(db: Session, args: dict[str, Any], locale: str) -> Answer | None:
    city = str(args.get("city") or args.get("poi") or "").strip()
    # 日期参数规范化：模型可能传「现在/今天/阳朔」等无效值，只认已知粒度，否则按当天。
    raw_date = str(args.get("date") or "").strip().lower()
    if raw_date in ("today", "今天", "今日", "hôm nay", "hôm nay", "ngày nay", "วันนี้", ""):
        date_hint = "today"
    elif raw_date in ("tomorrow", "明天", "明日", "ngày mai", "ngày mai", "ngày mai", "พรุ่งนี้"):
        date_hint = "tomorrow"
    elif raw_date in ("day_after_tomorrow", "后天", "ngày mốt", "มะรืนนี้"):
        date_hint = "day_after_tomorrow"
    else:
        date_hint = "today"
    result = weather_mod.fetch_weather(city, date_hint)
    if result is None:
        return None
    text = f"{city}{result.date}天气：{result.text}（观测时间 {result.observed_at}）"
    return Answer(text=text, citations=[], source=result.source,
                  answer_source="weather", cache_hit=False)


def _recommend_pois(db: Session, args: dict[str, Any], locale: str) -> Answer | None:
    """调现有 services/recommend 的区域聚合，返回 2–3 候选 + 一句理由。"""
    from app.services import recommend as rec_svc

    city = str(args.get("city") or "").strip() or None
    theme = str(args.get("theme") or "sights")
    scope = {"culture": "culture", "food": "food", "lodging": "lodging"}.get(theme, "sights")
    if db is None:
        return None
    payload = rec_svc.recommend(db, scope=scope, city=city, locale=locale, limit=3)
    items = payload.get("items") or []
    if not items:
        return None
    lines = []
    for item in items[:3]:
        name = item.get("name_zh") or item.get("name") or ""
        reason = item.get("ticket") or item.get("open_hours") or "台账有记录，可按开放时间前往。"
        lines.append(f"{name}：{reason}")
    citations = [c.get("original_text") for i in items[:3]
                 for c in (i.get("citations") or []) if c.get("original_text")]
    return Answer(text="\n".join(lines), citations=citations[:3],
                  source="台账推荐", answer_source="recommend", cache_hit=False)


def _poi_search(db: Session, args: dict[str, Any], locale: str) -> Answer | None:
    """走 POI 库精确 / 子串检索；上下文城市用于指代消解（不写槽位）。"""
    from app.facts import search as search_mod

    name = str(args.get("poi") or args.get("keyword") or "").strip()
    if not name or db is None:
        return None
    pois = search_mod.tokenize(name)
    q = db.query(Poi).filter(Poi.status == "active")
    rows: list[Poi] = []
    for token in pois:
        rows.extend(db.query(Poi).filter(Poi.status == "active",
                                         Poi.name_zh.ilike(f"%{token}%")).limit(10).all())
    if not rows:
        rows = q.limit(0).all()
    if not rows:
        return None
    seen: set[int] = set()
    lines = []
    for p in rows:
        if p.id in seen:
            continue
        seen.add(p.id)
        address = p.address_zh or ""
        reason = _POI_REASON.get(p.name_zh, "")
        lines.append(f"{p.name_zh}：{address}" + (f"。{reason}" if reason else ""))
        if len(lines) >= 3:
            break
    if not lines:
        return None
    return Answer(text="\n".join(lines), citations=[], source="POI 台账",
                  answer_source="poi", cache_hit=False)


def _web_search(db: Session, args: dict[str, Any], locale: str) -> Answer | None:
    """联网搜索：本地台账没有时，从外部检索取数并附出处链接。

    纪律：只返回检索到的标题/摘要/链接，**不编造**；搜索结果只作补充参考，
    事实类问题仍以台账 source_quote 为权威。无网络/无结果返回 None（走兜底）。

    Task 7（P0-3）：签证/入境查询先做主体规范化；结果主体答反 → 降级为官方公告。
    """
    orig_query = str(args.get("query") or args.get("keyword") or args.get("poi") or "").strip()
    if not orig_query:
        return None
    query = orig_query
    try:
        from app.validator.visa_subject_guard import is_visa_question, normalize_visa_query

        if is_visa_question(query):
            norm = normalize_visa_query(query, locale)
            if norm:
                query = norm
    except Exception:
        pass
    results = search_mod_web.search(query, max_results=3)
    if not results:
        return None
    lines = []
    citations = []
    for i, r in enumerate(results, 1):
        snippet = (r.get("snippet") or "").strip()
        lines.append(f"{i}. {r.get('title')}" + (f"：{snippet}" if snippet else ""))
        citations.append(f"{r.get('title')}（{r.get('url')}）" if snippet else str(r.get("url") or ""))
    text = "\n".join(lines)
    try:
        from app.validator.visa_subject_guard import (
            answer_subject_reversed,
            fallback_visa_answer,
            is_visa_question,
        )

        if is_visa_question(orig_query) and answer_subject_reversed(orig_query, text):
            text = fallback_visa_answer(locale, citations)
    except Exception:
        pass
    return Answer(text=text, citations=citations,
                  source="联网搜索", answer_source="web_search", cache_hit=False)


TOOLS: dict[str, Callable[[Session, dict[str, Any], str], Answer | None]] = {
    "fact_hours": _fact_hours,
    "fact_ticket": _fact_ticket,
    "fact_taboo": _fact_taboo,
    "fact_transfer": _fact_transfer,
    "weather": _weather,
    "recommend_pois": _recommend_pois,
    "poi_search": _poi_search,
    "web_search": _web_search,
}


def execute(tool: str, args: dict[str, Any] | None, *, db: Session,
            locale: str) -> Answer | None:
    """统一执行入口：结构化日志 + 异常吞掉（问答失败不影响规划主链）。"""
    func = TOOLS.get(tool)
    if func is None:
        return None
    started = time.monotonic()
    result: Answer | None = None
    error = ""
    try:
        result = func(db, args or {}, locale)
    except Exception as exc:
        error = str(exc)
        logger.warning("qa_tool_failed", extra={"extra_fields": {"tool": tool, "err": error}})
    latency_ms = int((time.monotonic() - started) * 1000)
    logger.info("qa_tool_call", extra={"extra_fields": {
        "tool": tool,
        "args": args or {},
        "ms": latency_ms,
        "hit_count": 0 if result is None else len(result.citations) + (1 if result.text else 0),
        "result_source": error or (result.answer_source if result else "none"),
    }})
    return result
