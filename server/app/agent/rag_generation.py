"""RAG 生成层：按 `rag-prompt-optimized.md` v1.1（优化版）的「检索后生成」。

定位
----
这是「一次性检索 → 严格 JSON 生成」的独立生成链路，与现有 `qa_graph` 的 ReAct
多工具循环**并列**（不替换、不改 SSE 契约）：调用方拿到 `RagResult` 后自行决定
怎么展示。之所以单独成模块，是因为提示词要求的输出是严格 JSON（intent_type /
confidence / citations / missing_info / follow_up_suggestions），并要经过
数字守卫、引用白名单、权限守卫、注入守卫等多道代码校验。

数据映射（本项目 vs 提示词假设的 Chunk 元数据）
------------------------------------------------
| 提示词字段 | 本项目来源 |
|---|---|
| `chunk_id` | `fact_<fact_id>_<locale>`（一条事实 + 语种） |
| `doc_title` | `fact_sources.title`（渲染时替换内部换行） |
| `updated_at` | `fact_records.fetched_at`（YYYY-MM-DD） |
| `source` | `fact_sources.url`（无则退回 title） |
| `access_level` | 全量 `public`（本库无分级内容） |
| `category` | `fact_records.category` |
| `lang` | `fact_records.translations` 的 locale（zh-CN / en / vi-VN / th-TH） |
| `country` | `"CN"`（本库全为中国广西数据） |
| `content` | `answer_text`（回答的事实原文） |

两个刻意的差异（不是漏做）
--------------------------
1. **权限**：本项目源数据全是公开信息，所以 `access_level` 一律 `public`；
   权限守卫仍保留（防止未来接入分级内容时退化）。
2. **冲突**：提示词要求「同层级冲突不裁决」。本项目台账用 `conflict_group`
   标冲突组，`rank_facts()` 会在同一组里只保留最高可信一条。这套 RAG 生成
   直接吃 `hybrid_search` 的 Top-K，因此**同一 conflict_group 的事实都会被保留**，
   交给提示词的冲突处理规则（列表双方 + 建议向官方确认）。这与现有台账精排的
   「择一」是两种口径，二者不要混用。

占位符渲染
----------
原文明确要求：**不要对整段 prompt 调 `str.format()`**（JSON 花括号冲突）。
本模块用正则一次性替换 `{today}` 等占位符；替换进去的值（尤其用户 query）不会
被再次当占位符处理——防注入。

用法：
    res = await generate_rag_answer(db, "遇龙河竹筏哪些人不能坐",
                                   user_lang="zh-CN", user_id=1,
                                   access_level="public",
                                   user_preferences="无")
    res.answer / res.intent_type / res.citations ...
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Awaitable, Callable

from app.core import clock
from app.core.config import get_settings
from app.validator.answer_guards import (  # noqa: F401  (保留对外名称，行为委托到公共守卫)
    check_citations,
    check_internal_leak,
    check_language,
    check_numbers,
    check_permission_words,
    downgrade_number_sentences,
)

logger = logging.getLogger("zhiyou.agent.rag_generation")

from app.agent.rag_compose import clamp_confidence  # noqa: E402  (Task 4：置信度夹取)

_PROMPT_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "prompts", "rag_generation.txt")

#: intent_type 枚举（与提示词一致）
INTENT_TYPES = ("可回答", "部分可回答", "信息不足", "超出范围", "敏感违规")
#: 置信度区间（提示词的「置信度与类型绑定」）
CONFIDENCE_BANDS = {
    "可回答": (0.8, 1.0),
    "部分可回答": (0.5, 0.79),
    "信息不足": (0.0, 0.3),
    "超出范围": (0.0, 0.2),
    "敏感违规": (0.0, 0.2),
}
#: 用户权限等级（数值越大权限越高；全量数据均为 public）
ACCESS_LEVELS = ("public", "member", "vip")
_ACCESS_RANK = {"public": 0, "member": 1, "vip": 2}

_LOCALE_FALLBACK: dict[str, str] = {
    "zh-CN": ("抱歉，我目前的资料里没有找到与这个问题直接相关的信息，"
              "无法给出可靠答案。建议换个说法，或向景区官方确认。"),
    "en": ("Sorry, I couldn't find directly relevant information in my current "
           "sources, so I can't give a reliable answer. Try rephrasing, or "
           "confirm with the official scenic area."),
    "vi-VN": ("Xin lỗi, hiện tôi chưa tìm được thông tin liên quan trực tiếp "
              "trong nguồn hiện có nên không thể trả lời chắc chắn. Bạn có thể "
              "hỏi cách khác hoặc xác nhận với khu du lịch chính thức."),
    "th-TH": ("ขออภัย ฉันไม่พบข้อมูลที่เกี่ยวข้องโดยตรงในแหล่งข้อมูลปัจจุบัน "
              "จึงไม่สามารถตอบอย่างน่าเชื่อถือได้ ลองเปลี่ยนคำถามหรือตรวจสอบ "
              "กับสถานที่ท่องเที่ยวโดยตรงอีกครั้ง"),
}


# ------------------------------------------------------------------ 模板
def load_system_template() -> str:
    """读取主系统提示词 + few-shot 示例（不含「三、工程配套」——那是给代码看的）。

    原文的工程配套是给开发者的规范，不是给模型的提示词，所以只取前两段。
    """
    with open(_PROMPT_FILE, "r", encoding="utf-8") as f:
        md = f.read()
    blocks = re.findall(r"```text\s*\n(.*?)\n```", md, re.S)
    main = next((b for b in blocks if "你是「智游东盟」" in b), None)
    fewshot = next((b for b in blocks if "## 示例" in b), None)
    if main and fewshot:
        return main.rstrip() + "\n\n" + fewshot.lstrip("\n")
    # 兜底：原样返回（仍可运行，但会带上工程说明）
    return md


_PLACEHOLDER_RE = re.compile(
    r"\{(today|user_id|access_level|user_lang|user_preferences|query|retrieved_chunks)\}")


def render_prompt(template: str, values: dict[str, str]) -> str:
    """一次性替换占位符。

    为什么不用 `str.format`：模板里有 JSON 花括号示例，调用会抛 ValueError。
    为什么一次性替换：th 的值（如用户 query）里若含 `{today}`，后续逐次 replace
    会把它当占位符再替换——单次 re.sub 不会有这个问题（防注入）。
    """
    def _sub(m: re.Match) -> str:
        return str(values.get(m.group(1), ""))
    return _PLACEHOLDER_RE.sub(_sub, template)


# ------------------------------------------------------------------ Chunk
def render_chunks(chunks: list[dict[str, Any]]) -> str:
    """把 chunk 列表渲染成提示词要求的 `[Chunk N] ...` 文本。"""
    if not chunks:
        return "（无检索结果）"
    out: list[str] = []
    for i, c in enumerate(chunks, start=1):
        title = str(c.get("doc_title") or "").replace("\n", " ").strip()
        content = str(c.get("content") or "").strip()
        # 单块长度上限：提示词要求 ≤500 tokens，按字符保守截到 1200 字符
        if len(content) > 1200:
            content = content[:1200] + "…"
        out.append(
            f"[Chunk {i}]\n"
            f"chunk_id: {c.get('chunk_id')}\n"
            f"doc_title: {title}\n"
            f"updated_at: {c.get('updated_at') or ''}\n"
            f"source: {c.get('source') or ''}\n"
            f"access_level: {c.get('access_level') or 'public'}\n"
            f"category: {c.get('category') or ''}\n"
            f"lang: {c.get('lang') or ''}\n"
            f"content: {content}"
        )
    return "\n".join(out)


def _fmt_date(v: Any) -> str:
    if isinstance(v, (date, datetime)):
        return v.date().isoformat() if isinstance(v, datetime) else v.isoformat()
    return str(v or "")


def chunks_from_hits(db: Any, hits: list[dict[str, Any]], *, locale: str) -> list[dict[str, Any]]:
    """把 `hybrid_search` 的召回结果补成带全部元数据的 chunk。

    `hybrid_search` 返回的 hit 只有 id / 类别 / 文本 / 分数；doc_title、source、
    updated_at 在 `fact_sources`、`fact_records` 上，这里查库补全。
    """
    from app.models import FactRecord, FactSource, Poi

    chunks: list[dict[str, Any]] = []
    for h in hits:
        fid = h.get("id")
        if fid is None:
            continue
        rec = db.get(FactRecord, int(fid))
        if rec is None:
            continue
        src = db.get(FactSource, rec.source_id) if rec.source_id else None
        poi = db.get(Poi, rec.poi_id) if rec.poi_id else None
        title = ((src.title if src else "") or rec.fact_key or f"fact_{rec.id}").strip()
        # 标题里不能带换行/方括号（会被 [来源: ...] 解析坏）
        title = re.sub(r"\s+", " ", title).replace("[", "（").replace("]", "）")
        chunks.append({
            "chunk_id": f"fact_{rec.id}_{locale}",
            "fact_id": rec.id,
            "doc_title": title,
            "updated_at": _fmt_date(rec.fetched_at),
            "source": (getattr(src, "url", None) or title) if src else title,
            "access_level": "public",          # 本库全为公开信息
            "category": rec.category or "",
            "lang": locale,
            "country": "CN",
            "content": (rec.answer_text or "").strip(),
            "score": float(h.get("score") or 0.0),
            "poi_name_zh": (poi.name_zh if poi else None),
            "conflict_group": getattr(rec, "conflict_group", None),
            # Task 4c：确定性拼装需要按目标语种取译文原文（`translations[locale].quote`），
            # 否则非中文语种的确定性答案会因为 chunk 内容恒为中文而触发语言守卫。
            "translations": dict(rec.translations or {}),
        })
    return chunks


# ------------------------------------------------------------------ 校验
# 守卫能力已抽到 `app.validator.answer_guards`（Task 2：ReAct 与 RAG 共用同一套
# 数字/引用/泄露/权限/语言判定口径）。本模块只保留 RAG 专属的结构性校验
# （必填字段、intent 枚举、置信度区间），底层判定一律委托公共模块。


def language_issue(answer: str, user_lang: str | None) -> str | None:
    """基础语言检查（提示词 §3.2 第 6 条）。返回 issue 描述或 None（通过）。

    委托公共 `check_language`，保留本函数签名以兼容既有调用方。
    """
    issues = check_language(answer, user_lang)
    return issues[0] if issues else None


def _answer_numbers_ok(answer: str, context: str) -> bool:
    """数字守卫：answer 里的每个数字都能在上下文里找到原样出处。"""
    return not check_numbers(answer, context)


def _translate_guard_issue(issue: str) -> str:
    """把公共守卫的规则码翻译成带中文标签的描述（保留关键词，便于定位）。"""
    rule, _, detail = issue.partition(": ")
    labels = {
        "number_not_traceable": "answer 中有数字在上下文里找不到原样出处",
        "citation_chunk_not_allowed": "citations 含上下文之外的 chunk_id",
        "citation_source_tag_not_allowed": "answer 的来源标注不在上下文",
        "internal_field_leak": "answer 含内部字段/提示词",
        "permission_word_leak": "public 用户 answer 命中权限敏感词",
        "language_mismatch": "answer 未用要求的语言输出",
    }
    label = labels.get(rule)
    return f"{label}: {detail}" if label else issue


def validate_rag_output(
    obj: Any,
    chunks: list[dict[str, Any]],
    *,
    access_level: str = "public",
    user_lang: str | None = None,
    query_pois: frozenset[str] | set[str] | None = None,
) -> list[str]:
    """输出后校验（提示词 §3.2 的代码防线）。返回违规列表；空列表=通过。"""
    issues: list[str] = []
    if not isinstance(obj, dict):
        return ["输出不是 JSON 对象"]

    for key in ("answer", "intent_type", "confidence", "citations",
                "missing_info", "follow_up_suggestions"):
        if key not in obj:
            issues.append(f"缺少必填字段 {key}")
    if issues:
        return issues

    answer = obj.get("answer")
    if not isinstance(answer, str) or not answer.strip():
        issues.append("answer 为空或非字符串")
        answer = ""
    intent = obj.get("intent_type")
    if intent not in INTENT_TYPES:
        issues.append(f"intent_type 非法: {intent!r}")
    conf = obj.get("confidence")
    if not isinstance(conf, (int, float)) or not (0.0 <= float(conf) <= 1.0):
        issues.append(f"confidence 非法: {conf!r}")
    elif intent in CONFIDENCE_BANDS:
        lo, hi = CONFIDENCE_BANDS[intent]
        if not (lo <= float(conf) <= hi):
            issues.append(f"confidence {conf} 不在 {intent} 区间 [{lo},{hi}]")

    cites = obj.get("citations")
    if not isinstance(cites, list):
        issues.append("citations 不是数组")
        cites = []
    # 引用白名单：chunk_id / doc_title / answer 里的 [来源: 标题] 一律走公共守卫。
    for issue in check_citations(answer, cites, chunks):
        issues.append(_translate_guard_issue(issue))

    # 信息不足 / 超出范围 / 敏感违规时 citations 应为空
    if intent in ("信息不足", "超出范围", "敏感违规") and cites:
        issues.append(f"intent_type={intent} 时 citations 应为空数组")

    # POI 绑定校验（Task 4：修「跨 POI 混淆」）：
    # 问句明确指向单一库内 POI、检索里也有该 POI 的 chunk，而模型引用的全部是
    # 其它 POI 的 chunk → 判违规（答案内容大概率串了别的景点，交给重试/确定性拼装）。
    if query_pois:
        _by_id = {str(c.get("chunk_id")): c for c in chunks if c.get("chunk_id")}
        target_chunks = [c for c in chunks
                         if (c.get("poi_name_zh") or "") in query_pois]
        if target_chunks and cites:
            cited_pois = {_by_id.get(str(c.get("chunk_id") or ""), {}).get("poi_name_zh")
                          for c in cites if isinstance(c, dict)}
            cited_pois.discard(None)
            if cited_pois and all(p not in query_pois for p in cited_pois):
                issues.append("citations_poi_mismatch: 引用的 chunk 与问句目标 POI 不符")

    for key in ("missing_info", "follow_up_suggestions"):
        val = obj.get(key)
        if not isinstance(val, list) or not all(isinstance(x, str) for x in val):
            issues.append(f"{key} 应为字符串数组")
        elif len(val) > 3:
            issues.append(f"{key} 超过 3 条")

    # 注入 / 权限 / 数字 / 语言守卫：全部委托公共模块。
    for issue in check_internal_leak(answer):
        issues.append(_translate_guard_issue(issue))
    for issue in check_permission_words(answer, access_level):
        issues.append(_translate_guard_issue(issue))
    context = "\n".join(
        f"{c.get('updated_at') or ''}\n{c.get('doc_title') or ''}\n{c.get('content') or ''}"
        for c in chunks)
    for issue in check_numbers(answer, context):
        issues.append(_translate_guard_issue(issue))
    if answer:
        lang_issue = language_issue(answer, user_lang)
        if lang_issue:
            issues.append(lang_issue)

    # ---- Task 3：冲突组边界（同 conflict_group 多条事实都进了 chunks）----
    # 提示词要求「同层级冲突不裁决、列双方并建议向官方确认」。可判定的底线：
    # 1) 不得给 intent=可回答（单一结论）；2) 必须引用冲突组内的来源；3) 必须提示存在不同说法。
    group_ids: dict[str, set[str]] = {}
    for c in chunks:
        g = c.get("conflict_group")
        if g:
            group_ids.setdefault(str(g), set()).add(str(c.get("chunk_id") or ""))
    for g, ids_in_group in group_ids.items():
        if len(ids_in_group) < 2:
            continue
        if intent == "可回答":
            issues.append(f"conflict_unresolved: 冲突组 {g} 有多条事实，不得给单一结论")
        cited_ids = {str(c.get("chunk_id")) for c in cites if isinstance(c, dict)}
        if not (cited_ids & ids_in_group):
            issues.append(f"conflict_missing_citation: 未引用冲突组 {g} 的来源")
        if not any(k in answer for k in ("不同说法", "不一致", "官方确认", "待核实",
                                          "另一种说法", "存在冲突")):
            issues.append(f"conflict_not_disclosed: 未提示冲突组 {g} 存在不同说法")

    return issues


# ------------------------------------------------------------------ 结果
@dataclass
class RagResult:
    answer: str = ""
    intent_type: str = "信息不足"
    confidence: float = 0.0
    citations: list[dict[str, str]] = field(default_factory=list)
    missing_info: list[str] = field(default_factory=list)
    follow_up_suggestions: list[str] = field(default_factory=list)
    fallback: bool = False
    issues: list[str] = field(default_factory=list)
    #: 答案来源：rag（LLM 生成）/ deterministic_rag（确定性接地拼装）/ fallback（兜底）
    answer_source: str = "rag"
    used_chunks: list[str] = field(default_factory=list)
    #: 本次回答引用到的最新资料日期（chunks 的 updated_at 最大值；Task 5 用）
    fresh_at: str | None = None
    #: Task 2 分段计时（ms）：embed/vector/lexical/rerank/guard/llm/pipeline/total
    timings: dict[str, float] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "answer": self.answer, "intent_type": self.intent_type,
            "confidence": self.confidence, "citations": self.citations,
            "missing_info": self.missing_info,
            "follow_up_suggestions": self.follow_up_suggestions,
            "fallback": self.fallback, "issues": self.issues,
            "answer_source": self.answer_source,
            "used_chunks": self.used_chunks, "fresh_at": self.fresh_at,
            "timings": self.timings,
        }


def fallback_result(user_lang: str = "zh-CN") -> RagResult:
    """空检索 / 校验连续失败时的固定兜底（不调用 LLM 编答案）。"""
    lang = (user_lang or "zh-CN").strip()
    text = _LOCALE_FALLBACK.get(lang) or _LOCALE_FALLBACK["zh-CN"]
    return RagResult(answer=text, intent_type="信息不足", confidence=0.0,
                     fallback=True, issues=[])


def _query_hash(query: str) -> str:
    """查询指纹（不记录用户原文，只记摘要，便于聚合）。"""
    return hashlib.md5((query or "").strip().encode("utf-8")).hexdigest()[:16]


def _log_rag_call(
    *,
    started: float,
    query: str,
    user_lang: str,
    country: str,
    access_level: str,
    retrieval_hit: int,
    top_score: float,
    chunks: int,
    res: RagResult,
    llm_retry: int,
    guard_issues: list[str],
    timings: dict[str, float] | None = None,
    rollout_ratio: float | None = None,
    rollout_bucket: float | None = None,
    llm_state: dict[str, Any] | None = None,
) -> None:
    """结构化埋点 `rag_call`（Task 3）。字段齐全、不记录用户原文。"""
    tm = timings or {}
    ls = llm_state or {}
    logger.info("rag_call", extra={
        "extra_fields": {
            "route": "rag",
            "rollout_ratio": rollout_ratio,
            "bucket": rollout_bucket,
            "llm_failed": bool(ls.get("failed", False)),
            "llm_timeout": bool(ls.get("timeout", False)),
            "llm_error_kind": ls.get("kind"),
            "timeout_to_compose": bool(ls.get("timeout")
                                       and res.answer_source == "deterministic_rag"),
            "retrieval_hit": retrieval_hit,
            "top_score": top_score,
            "chunks": chunks,
            "intent_type": res.intent_type,
            "confidence": res.confidence,
            "fallback": res.fallback,
            "answer_source": res.answer_source,
            "guard_issues": guard_issues,
            "llm_retry": llm_retry,
            "latency_ms": int((_now() - started) * 1000),
            # Task 2 分段计时（不含 LLM 的 pipeline_ms 是延迟门禁口径；llm_ms 单列）
            "embed_ms": tm.get("embed_ms", 0.0),
            "vector_ms": tm.get("vector_ms", 0.0),
            "lexical_ms": tm.get("lexical_ms", 0.0),
            "rerank_ms": tm.get("rerank_ms", 0.0),
            "guard_ms": tm.get("guard_ms", 0.0),
            "llm_ms": tm.get("llm_ms", 0.0),
            "pipeline_ms": tm.get("pipeline_ms", tm.get("total_ms", 0.0)),
            "total_ms": tm.get("total_ms", 0.0),
            "locale": user_lang,
            "country": country,
            "query_len": len(query or ""),
            "query_hash": _query_hash(query),
            "access_level": access_level,
        },
    })


def _now() -> float:
    import time

    return time.monotonic()


#: 看似「点了具体地名/景点」的词形（中文 / 英文 / 越南语 / 泰语）。
#: 命中且查询里又没有库内已知 POI 名 → 视为库外景点，RAG 返回兜底（不调 LLM）。
_PLACE_LIKE_RE = re.compile(
    r"(景区|景点|博物[院馆]|故宫|乐园|公园|瀑布|古镇|古村|梯田|寺|庙|塔|湖|洞|岛|"
    r"海滩|沙滩|山|河|江|城|关|寨|村|镇|遗址|陵|王府|步行街|码头|"
    r"\b(?:scenic\s+area|park|disneyland|museum|palace|temple|waterfall|mountain|"
    r"river|island|beach|lake|cave|old\s+town|village|zoo|garden|square|tower)\b|"
    r"vịnh|thác|núi|đảo|chùa|đền|hang|hồ|vườn|khu du lịch|"
    r"ปราสาท|วัด|อุทยาน|น้ำตก|เกาะ|ถ้ำ|ภูเขา|เมือง|หมู่บ้าน|ทะเล|ชายหาด|โบราณสถาน)",
    re.IGNORECASE,
)


def known_poi_mentioned(db: Any, query: str) -> bool:
    """查询是否显式提到库内 active POI 的全名、去后缀/前缀后的短名，或城市名。

    为什么抽成公共 helper：Task 4 的路由（`should_use_rag`）需要判断「有没有明确目标」
    （没有目标 = 裸问题 → 走 ReAct 追问），而 `_poi_grounding_ok` 用它判断「是否库内实体」。
    Task 4 的分工：**接地守卫负责「库外实体错答」；路由条件负责「无目标乱答」**，不可互替。

    仅对真实 SQLAlchemy Session 生效；无 DB/测试桩返回 False（路由此时应走 ReAct）。
    """
    try:
        from sqlalchemy.orm import Session as _SA_Session

        if db is None or not isinstance(db, _SA_Session):
            return False
        from app.models import Poi

        q = (query or "").strip()
        if not q:
            return False
        q_low = q.lower()
        rows = (db.query(Poi.name_zh, Poi.name_en, Poi.name_vi, Poi.name_th, Poi.city)
                .filter(Poi.status == "active").all())
        _suffixes = ("旅游度假区", "旅游风景区", "风景名胜区", "生态旅游区", "旅游景区",
                     "旅游区", "景区", "景点", "古镇", "风景区")
        for row in rows:
            for name in row[:4]:
                n = str(name or "").strip()
                if len(n) < 2:
                    continue
                if n.lower() in q_low:
                    return True
                # 口语/台账问句常用短名：「银子岩溶洞游览要注意什么」对应 POI
                # 「广西…荔浦市银子岩旅游度假区」→ 先去掉景点类型后缀（避免把
                # 「旅游度假区」的「区」当行政区划），再去掉行政区前缀做别名匹配。
                short = n
                for suf in _suffixes:
                    if short.endswith(suf) and len(short) > len(suf) + 1:
                        short = short[: -len(suf)]
                        break
                short = re.sub(r"^.*(?:市|县|区|州|旗)", "", short)
                if len(short) >= 2 and short.lower() in q_low:
                    return True
        # 城市名（如「南宁市到防城港市的高铁要多久」）也算显式目标
        for row in rows:
            city = str(row[4] or "").strip()
            if city and (city in q or city.rstrip("市") in q):
                return True
        return False
    except Exception:
        return False


#: POI 名缓存（60s TTL）：`mentioned_poi_zh_names` 每题全表扫 active POI（实测 ~350ms），
#: 会把「不含 LLM」的 pipeline 口径顶过 300ms 门禁——POI 名极少变化，进程级缓存即可。
_POI_NAME_CACHE: tuple[float, list] = (0.0, [])
_POI_NAME_CACHE_TTL_S = 60.0


def mentioned_poi_zh_names(db: Any, query: str) -> frozenset[str]:
    """查询显式提到的库内 POI（返回这些 POI 的 name_zh 全名集合）。

    Task 4 的 POI 绑定校验用：问句明确指向某 POI 时，模型引用却全是其它 POI 的
    chunk → 判违规（跨 POI 混淆）。与 `known_poi_mentioned` 共用同一套别名
    （全名/去后缀短名/城市名）匹配逻辑；仅对真实 SQLAlchemy Session 生效。
    """
    try:
        from sqlalchemy.orm import Session as _SA_Session

        if db is None or not isinstance(db, _SA_Session):
            return frozenset()
        from app.models import Poi

        q = (query or "").strip()
        if not q:
            return frozenset()
        q_low = q.lower()
        global _POI_NAME_CACHE
        ts, rows = _POI_NAME_CACHE
        now = _now()
        if now - ts > _POI_NAME_CACHE_TTL_S or not rows:
            rows = (db.query(Poi.name_zh, Poi.name_en, Poi.name_vi, Poi.name_th, Poi.city)
                    .filter(Poi.status == "active").all())
            _POI_NAME_CACHE = (now, rows)
        _suffixes = ("旅游度假区", "旅游风景区", "风景名胜区", "生态旅游区", "旅游景区",
                     "旅游区", "景区", "景点", "古镇", "风景区")
        hit: set[str] = set()
        for row in rows:
            zh = str(row[0] or "").strip()
            matched = False
            for name in row[:4]:
                n = str(name or "").strip()
                if len(n) < 2:
                    continue
                if n.lower() in q_low:
                    matched = True
                    break
                short = n
                for suf in _suffixes:
                    if short.endswith(suf) and len(short) > len(suf) + 1:
                        short = short[: -len(suf)]
                        break
                short = re.sub(r"^.*(?:市|县|区|州|旗)", "", short)
                if len(short) >= 2 and short.lower() in q_low:
                    matched = True
                    break
            if matched and zh:
                hit.add(zh)
        return frozenset(hit)
    except Exception:
        return frozenset()


def _poi_grounding_ok(db: Any, query: str, locale: str = "zh-CN") -> bool:
    """查询「实体接地」检查：点了库外景点（如北京故宫/上海迪士尼）就拒绝作答。

    为什么：评测 `boundary_empty` 3/3 被错答——问「北京故宫博物院门票多少钱」，
    向量把广西某景区 ticket 事实召回（top 0.96 甚至高于正例），LLM 若照抄就答成
    「门票 60 元」。纯相关性阈值拦不住（分值与正例重叠）。
    这里用**确定性**的实体信号：
    - 查询含任意库内 active POI 的 zh/en/vi/th 名称之一 → 放行（库内景点）；
    - 否则若查询里有「地名/景点词形」或 `prep_check.FOREIGN_PLACES` 命中 → 判库外，返回 False；
    - 两者都不是（通用的「几点开门」类）→ 放行，交给后续检索/生成。
    仅对真实 SQLAlchemy Session 生效（测试桩/无 DB 场景放行，避免破坏旧单测）。
    """
    try:
        from sqlalchemy.orm import Session as _SA_Session

        if db is None or not isinstance(db, _SA_Session):
            return True
        q = (query or "").strip()
        if not q:
            return True
        if known_poi_mentioned(db, q):
            return True
        from app.agent.prep_check import FOREIGN_PLACES

        q_low = q.lower()
        # 没有命中任何库内景点名：看是否在说一个具体景点/地点
        if any(p and (p.lower() in q_low) for p in FOREIGN_PLACES):
            return False
        if _PLACE_LIKE_RE.search(q):
            return False
        return True
    except Exception:  # 任何异常放行（不做过度拦截）
        return True


def _parse_json(text: str) -> Any:
    """宽容地从模型输出里取 JSON（去 ``` 围栏、取首尾花括号）。"""
    t = (text or "").strip()
    if t.startswith("```"):
        t = re.sub(r"^```[a-zA-Z]*\s*", "", t)
        t = re.sub(r"\s*```\s*$", "", t)
    try:
        return json.loads(t)
    except Exception:
        pass
    i, j = t.find("{"), t.rfind("}")
    if i >= 0 and j > i:
        try:
            return json.loads(t[i:j + 1])
        except Exception:
            return None
    return None


def _fix_source_tags(answer: str, filled: list[dict[str, str]]) -> str:
    """把 answer 中与代码填充标题不符的 `[来源: 标题]` 纠正为正确标题（Task 4）。"""
    correct = [str(c.get("doc_title") or "") for c in filled if c.get("doc_title")]
    if not correct:
        return answer
    correct_set = set(correct)
    first = correct[0]

    def _sub(m: re.Match) -> str:
        title = m.group(1).strip()
        if title and title not in correct_set:
            return f"[来源: {first}]"
        return m.group(0)

    return re.sub(r"\[来源\s*[:：]\s*([^\[\]]*)\]", _sub, answer)


def _reselect_citations(filled: list[dict[str, str]],
                        chunks: list[dict[str, Any]]) -> list[dict[str, str]]:
    """确定性引用重选（Task 4：修掉「引用了但选错 chunk」）。

    口径：citations 中的 chunk 必须真的包含答案关键事实。模型给过 used_fact 时：
    - cited chunk 内容包含 used_fact → 保留；
    - 否则在本次 chunks 里找包含 used_fact 的候选，**恰有一个**时纠正 chunk_id
      （多个候选说明证据重名，不拍脑袋替换，保持原样并交给守卫口径）。
    used_fact 为空时不动（无从判据）。
    """
    by_id = {str(c.get("chunk_id")): c for c in chunks if c.get("chunk_id")}
    out: list[dict[str, str]] = []
    for c in filled:
        uf = (c.get("used_fact") or "").strip()
        cid = str(c.get("chunk_id") or "")
        src = by_id.get(cid, {})
        content = str(src.get("content") or "")
        if uf and uf not in content:
            candidates = [ch for ch in chunks
                          if str(ch.get("chunk_id")) != cid and uf in str(ch.get("content") or "")]
            if len(candidates) == 1:
                better = candidates[0]
                logger.info("citation_corrected", extra={"extra_fields": {
                    "from": cid, "to": str(better.get("chunk_id")),
                    "reason": "used_fact not in cited chunk",
                }})
                c = dict(c)
                c["chunk_id"] = str(better.get("chunk_id"))
                c["doc_title"] = str(better.get("doc_title") or c.get("doc_title") or "")
        out.append(c)
    return out


def _to_result(obj: dict[str, Any], chunks: list[dict[str, Any]]) -> RagResult:
    cites = [c for c in (obj.get("citations") or []) if isinstance(c, dict)]
    dates = [str(c.get("updated_at") or "") for c in chunks if c.get("updated_at")]
    # Task 4：citations 由代码按 chunk_id 从本次 chunks 自动补全 doc_title/source，
    # 覆盖模型给错或漏给（chunk_id 不在白名单仍由守卫判违规）。
    chunk_index = {str(c.get("chunk_id")): c for c in chunks if c.get("chunk_id")}
    filled: list[dict[str, str]] = []
    for c in cites:
        cid = str(c.get("chunk_id") or "")
        src = chunk_index.get(cid, {})
        filled.append({
            "chunk_id": cid,
            # Task 4：doc_title 一律由代码从本次 chunks 填充，覆盖模型给错或漏给。
            "doc_title": str(src.get("doc_title") or c.get("doc_title") or ""),
            "used_fact": str(c.get("used_fact") or src.get("content") or "")[:80],
        })
    # Task 4：确定性引用重选——cited chunk 不含 used_fact 且恰有一个候选 chunk 含它时纠正
    filled = _reselect_citations(filled, chunks)
    intent = str(obj.get("intent_type") or "信息不足")
    conf = float(obj.get("confidence") or 0.0)
    # Task 4：answer 正文里的 `[来源: 标题]` 若与代码填充的标题不符，按代码纠正
    # （模型写错标题不直接失败）。
    answer = _fix_source_tags(str(obj.get("answer") or ""), filled)
    # Task 4：快路径事实问法由代码判定 intent，模型返回的 intent 与代码判定冲突时
    # 以代码为准；confidence 按区间夹取。
    code_intent = decide_intent(chunks, access_level="public")
    if intent in ("信息不足", "超出范围", "敏感违规") and code_intent in ("可回答", "部分可回答"):
        intent = code_intent
    conf = clamp_confidence(intent, conf)
    return RagResult(
        answer=answer,
        intent_type=intent,
        confidence=conf,
        citations=filled,
        missing_info=[str(x) for x in (obj.get("missing_info") or [])],
        follow_up_suggestions=[str(x) for x in (obj.get("follow_up_suggestions") or [])],
        used_chunks=[c["chunk_id"] for c in chunks],
        fresh_at=max(dates) if dates else None,
    )


def decide_intent(
    chunks: list[dict[str, Any]],
    *,
    access_level: str = "public",
) -> str:
    """快路径事实问法的 intent 由代码判定（Task 4）。

    - 检索无命中 / 接地拒绝（在调用方已处理）→ 信息不足；
    - 存在同 `conflict_group` 的多条事实 → 部分可回答；
    - 否则命中且权限过滤后 → 可回答。
    """
    if not chunks:
        return "信息不足"
    groups: dict[str, list[str]] = {}
    for c in chunks:
        g = c.get("conflict_group")
        if g:
            groups.setdefault(str(g), []).append(str(c.get("chunk_id") or ""))
    if any(len(v) >= 2 for v in groups.values()):
        return "部分可回答"
    return "可回答"


async def generate_rag_answer(
    db: Any,
    query: str,
    *,
    user_lang: str = "zh-CN",
    user_id: int | None = None,
    access_level: str = "public",
    user_preferences: str = "无",
    top_k: int = 5,
    today: str | None = None,
    complete_fn: Callable[..., Awaitable[Any]] | None = None,
    rollout_ratio: float | None = None,
    rollout_bucket: float | None = None,
) -> RagResult:
    """检索 → 渲染 → LLM → JSON 校验 → 返回 `RagResult`，并记 `rag_call` 埋点。

    - 检索为空 / 最高分 < 0.3 → 直接返回固定兜底（不调用 LLM）；
    - JSON 解析失败或校验不过 → 重试一次（temperature=0），仍失败 → 兜底；
    - 检索按 Task 3 传入 `valid_only=True` 与配置的时效窗口 `RAG_MAX_AGE_MONTHS`；
    - `complete_fn` 可注入（测试用），默认 `app.llm.agent.complete`。
    """
    from app.facts import vector

    started = _now()
    q = (query or "").strip()
    country = "CN"
    _timing: dict[str, float] = {}
    guard_ms = 0.0
    llm_ms = 0.0
    _llm_state: dict[str, Any] = {"failed": False, "timeout": False, "kind": None}

    def _finish(res: RagResult) -> RagResult:
        total = (_now() - started) * 1000.0
        tm: dict[str, float] = {k: round(float(v), 3) for k, v in _timing.items()}
        for k in ("embed_ms", "vector_ms", "lexical_ms", "rerank_ms"):
            tm.setdefault(k, 0.0)
        tm["guard_ms"] = round(guard_ms, 3)
        tm["llm_ms"] = round(llm_ms, 3)
        tm["total_ms"] = round(total, 3)
        tm["pipeline_ms"] = round(max(0.0, total - llm_ms), 3)
        res.timings = tm
        return res

    if not q:
        r = _finish(fallback_result(user_lang))
        _log_rag_call(
            started=started, query=q, user_lang=user_lang, country=country,
            access_level=access_level, retrieval_hit=0, top_score=0.0, chunks=0,
            res=r, llm_retry=0, guard_issues=[], timings=r.timings,
            rollout_ratio=rollout_ratio, rollout_bucket=rollout_bucket,
            llm_state=_llm_state,
        )
        return r

    # ---- 检索层：走 hybrid_search（跨语言召回 + 硬过滤 + Task 1 时效过滤）----
    # 过滤参数：valid_only 剔除过期事实；max_age_months 只对时效敏感类别生效。
    try:
        _settings = get_settings()
        hits = vector.hybrid_search(
            db, q, top_n=getattr(_settings, "rag_top_n", 50), limit=top_k, locale=user_lang,
            valid_only=True,
            max_age_months=_settings.rag_max_age_months,
            timing_out=_timing,
        )
    except Exception as ex:  # 向量失败 → 当作空检索，不阻断
        logger.warning("rag_generation_retrieval_failed", extra={"extra_fields": {"err": str(ex)}})
        hits = []

    chunks = chunks_from_hits(db, hits, locale=user_lang)
    # 权限初筛：只留 ≤ 用户等级的 chunk（提示词要求检索层先做，生成层再兜底）
    u_rank = _ACCESS_RANK.get(access_level, 0)
    chunks = [c for c in chunks if _ACCESS_RANK.get(c.get("access_level"), 0) <= u_rank]

    retrieval_hit = len(chunks)
    top_score = max((float(c.get("score") or 0.0) for c in chunks), default=0.0)
    # Task 4：问句明确指向的库内 POI（用于 POI 绑定校验与确定性拼装的 POI 优先）
    query_pois = mentioned_poi_zh_names(db, q)

    # 空结果或最高分过低 → 不调 LLM
    if not chunks or top_score < 0.3:
        r = _finish(fallback_result(user_lang))
        _log_rag_call(
            started=started, query=q, user_lang=user_lang, country=country,
            access_level=access_level, retrieval_hit=retrieval_hit, top_score=top_score,
            chunks=0, res=r, llm_retry=0, guard_issues=[], timings=r.timings,
            rollout_ratio=rollout_ratio, rollout_bucket=rollout_bucket,
            llm_state=_llm_state,
        )
        return r

    # 实体接地：查询点名了库外景点（评测 boundary_empty：北京故宫/上海迪士尼/泰国遗址）→
    # 直接兜底、不调 LLM（向量分数与正例重叠，相关性阈值拦不住）。
    if not _poi_grounding_ok(db, q, user_lang):
        r = _finish(fallback_result(user_lang))
        r.issues = ["out_of_scope_entity"]
        _log_rag_call(
            started=started, query=q, user_lang=user_lang, country=country,
            access_level=access_level, retrieval_hit=retrieval_hit, top_score=top_score,
            chunks=0, res=r, llm_retry=0,             guard_issues=["out_of_scope_entity"],
            timings=r.timings,
            rollout_ratio=rollout_ratio, rollout_bucket=rollout_bucket,
            llm_state=_llm_state,
        )
        return r

    # ---- 渲染 ----
    template = load_system_template()
    today_str = today or clock.today().isoformat()
    values = {
        "today": today_str,
        "user_id": str(user_id if user_id is not None else "游客"),
        "access_level": access_level,
        "user_lang": user_lang,
        "user_preferences": user_preferences or "无",
        "query": q,
        "retrieved_chunks": render_chunks(chunks),
    }
    prompt = render_prompt(template, values)

    if complete_fn is None:
        from app.llm.agent import complete as complete_fn  # type: ignore[assignment]

    last_issues: list[str] = []
    current_prompt = prompt
    llm_retry = 0
    rag_timeout = float(get_settings().rag_llm_timeout_s)
    # 12-24 Task 4：RAG_LLM_TIMEOUT_S 是整轮 RAG 的 LLM 总预算，不是「每次尝试」额度。
    # 否则 JSON 校验重试会叠加成 2×timeout（实测 15s 配置下拖到 ~19s，突破 15s 上限）。
    llm_deadline = _now() + rag_timeout
    for attempt in range(2):
        if attempt > 0:
            llm_retry = 1
        remaining = llm_deadline - _now()
        if remaining <= 0.05:
            if attempt > 0:
                _llm_state.update({"failed": True, "timeout": True, "kind": "budget"})
                last_issues = ["LLM 调用失败: timeout (total budget exhausted)"]
            break
        try:
            _t_llm = _now()
            res = await complete_fn([{"role": "user", "content": current_prompt}],
                                    json_mode=True, temperature=0,
                                    timeout_s=remaining)
        except Exception as ex:
            # 口径修正：LLM 失败/超时的等待耗时也计入 llm_ms（否则会漏进 pipeline_ms，
            # 把"不含 LLM"的延迟门禁口径污染成 15s 级别——实测 12-23 真实评测暴露）。
            llm_ms += (_now() - _t_llm) * 1000.0
            _err_str = str(ex)
            _err_low = _err_str.lower()
            _llm_state["failed"] = True
            _llm_state["timeout"] = ("timeout" in _err_low or "timed out" in _err_low
                                     or "超时" in _err_str)
            if _llm_state["timeout"]:
                _llm_state["kind"] = "timeout"
            elif "429" in _err_str:
                _llm_state["kind"] = "ratelimit"
            elif any(code in _err_str for code in ("500", "502", "503", "504")):
                _llm_state["kind"] = "server"
            else:
                _llm_state["kind"] = "other"
            logger.warning("rag_generation_llm_failed", extra={"extra_fields": {
                "err": str(ex)[:180], "llm_timeout": _llm_state["timeout"],
                "llm_error_kind": _llm_state["kind"]}})
            last_issues = [f"LLM 调用失败: {str(ex)[:120]}"]
            break
        llm_ms += (_now() - _t_llm) * 1000.0
        text = res[0] if isinstance(res, (tuple, list)) else res
        obj = _parse_json(text if isinstance(text, str) else str(text))
        if obj is None:
            last_issues = ["模型输出不是合法 JSON"]
        else:
            _t_guard = _now()
            last_issues = validate_rag_output(obj, chunks, access_level=access_level,
                                              user_lang=user_lang, query_pois=query_pois)
            guard_ms += (_now() - _t_guard) * 1000.0
            if not last_issues:
                out = _finish(_to_result(obj, chunks))
                out.answer_source = "rag"
                _log_rag_call(
                    started=started, query=q, user_lang=user_lang, country=country,
                    access_level=access_level, retrieval_hit=retrieval_hit,
                    top_score=top_score, chunks=retrieval_hit, res=out,
                    llm_retry=llm_retry,
                    guard_issues=[i.partition(":")[0] for i in out.issues],
                    timings=out.timings,
                    rollout_ratio=rollout_ratio, rollout_bucket=rollout_bucket,
                    llm_state=_llm_state,
                )
                return out
        # 重试时把未通过项告诉模型（只重试一次，temperature=0）
        if attempt == 0:
            current_prompt = (prompt + "\n\n【上次输出未通过校验，请修正后重新输出严格 JSON】\n"
                              + "\n".join(f"- {x}" for x in last_issues[:8]))

    # ---- Task 4c：两级降级。先确定性接地拼装（不调 LLM），仍无可用事实才 fallback ----
    if chunks:
        try:
            from app.agent.rag_compose import compose_deterministic

            comp = compose_deterministic(chunks, user_lang, access_level=access_level,
                                         prefer_pois=query_pois or None)
            comp_issues = validate_rag_output(comp, chunks, access_level=access_level,
                                              user_lang=user_lang, query_pois=query_pois)
            if not comp_issues:
                r = _finish(_to_result(comp, chunks))
                r.answer_source = "deterministic_rag"
                r.issues = last_issues
                _log_rag_call(
                    started=started, query=q, user_lang=user_lang, country=country,
                    access_level=access_level, retrieval_hit=retrieval_hit,
                    top_score=top_score, chunks=retrieval_hit, res=r,
                    llm_retry=llm_retry,
                    guard_issues=[i.partition(":")[0] for i in r.issues],
                    timings=r.timings,
                    rollout_ratio=rollout_ratio, rollout_bucket=rollout_bucket,
                    llm_state=_llm_state,
                )
                return r
            last_issues = comp_issues
        except Exception as ex:  # 拼装失败也不阻断，落兜底
            logger.warning("rag_compose_failed", extra={"extra_fields": {"err": str(ex)}})

    r = _finish(fallback_result(user_lang))
    r.issues = last_issues
    r.answer_source = "fallback"
    _log_rag_call(
        started=started, query=q, user_lang=user_lang, country=country,
        access_level=access_level, retrieval_hit=retrieval_hit, top_score=top_score,
        chunks=retrieval_hit, res=r, llm_retry=llm_retry,
        guard_issues=[i.partition(":")[0] for i in r.issues],
        timings=r.timings,
        rollout_ratio=rollout_ratio, rollout_bucket=rollout_bucket,
        llm_state=_llm_state,
    )
    return r
