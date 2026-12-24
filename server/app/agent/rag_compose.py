"""确定性接地拼装（Task 4c）。

不靠模型自由复述不变量：从本次检索到的 chunks 的**原文**取事实句，套四语中性模板 +
`[来源: 标题]` + 信息更新于，生成一段可直接展示的答案。所有数字逐字来自原文，
天然通过数字守卫（`check_numbers`）。

触发时机（`generate_rag_answer`）：LLM 超时/异常、重试耗尽、JSON 解析失败、
输出违反数字守卫、模型给出无出处数字 —— 先走本模块拼装；仅当无可用事实/接地拒绝时
才走现有 fallback。

标注 `answer_source="deterministic_rag"`，并进 `rag_call` 埋点。

不修改 `rag_generation` 的 system prompt 文本：全部通过代码层收口。
"""
from __future__ import annotations

import re
from typing import Any

#: 四语中性模板。`{body}` 为 chunk 原文，`{date}` 为信息更新时间，`{titles}` 为来源。
_TEMPLATES: dict[str, dict[str, str]] = {
    "zh-CN": {
        "prefix": "根据公开资料，",
        "fresh": "信息更新于 {date}。",
        "conflict_head": "关于该问题，资料中存在不同说法：",
        "conflict_tail": "两种说法不一致，建议出行前向景区官方确认。",
    },
    "en": {
        "prefix": "According to public sources, ",
        "fresh": "Information updated as of {date}.",
        "conflict_head": "The sources give different accounts of this question:",
        "conflict_tail": ("The two accounts differ; please confirm with the scenic area's "
                          "official channel before your trip."),
    },
    "vi-VN": {
        "prefix": "Theo nguồn công khai, ",
        "fresh": "Thông tin cập nhật từ {date}.",
        "conflict_head": "Các nguồn đưa ra thông tin khác nhau về câu hỏi này:",
        "conflict_tail": ("Hai thông tin không nhất quán, vui lòng xác nhận với kênh chính thức "
                          "của khu du lịch."),
    },
    "th-TH": {
        "prefix": "จากข้อมูลสาธารณะ ",
        "fresh": "ข้อมูลอัปเดต ณ {date}",
        "conflict_head": "แหล่งข้อมูลให้ข้อมูลที่แตกต่างกันเกี่ยวกับคำถามนี้:",
        "conflict_tail": ("ข้อมูลทั้งสองไม่ตรงกัน กรุณาตรวจสอบกับช่องทางราชการของสถานที่ท่องเที่ยว "
                          "อีกครั้ง"),
    },
}

#: 本地化月份名（en 全称 / th 泰文；vi 用 "tháng M năm Y"）。只做格式本地化，数字仍逐字来自原文。
_MONTH_NAMES: dict[str, tuple[str, ...]] = {
    "en": ("January", "February", "March", "April", "May", "June", "July",
           "August", "September", "October", "November", "December"),
    "th-TH": ("มกราคม", "กุมภาพันธ์", "มีนาคม", "เมษายน", "พฤษภาคม", "มิถุนายน",
              "กรกฎาคม", "สิงหาคม", "กันยายน", "ตุลาคม", "พฤศจิกายน", "ธันวาคม"),
}


def _tpl(user_lang: str) -> dict[str, str]:
    lang = (user_lang or "zh-CN").strip()
    return _TEMPLATES.get(lang) or _TEMPLATES["zh-CN"]


def _chunk_body(chunk: dict[str, Any], user_lang: str) -> str:
    """取该 chunk 在目标语种下的原文事实句（zh 用 answer_text，其余用译文 quote）。"""
    if (user_lang or "zh-CN").strip().lower().startswith("zh"):
        return str(chunk.get("content") or "").strip()
    tr = chunk.get("translations") or {}
    quote = str((tr.get(user_lang) or {}).get("quote") or "").strip()
    if quote:
        return quote
    return str(chunk.get("content") or "").strip()


def _fresh_date(chunks: list[dict[str, Any]], user_lang: str = "zh-CN") -> str:
    """取 chunks 中最新的 `updated_at`（YYYY-MM），按语言本地化格式（数字仍来自原文）。"""
    dates = sorted(str(c.get("updated_at") or "") for c in chunks if c.get("updated_at"))
    top = dates[-1] if dates else ""
    m = re.match(r"^(\d{4})-(\d{2})", top)
    if not m:
        return top
    year, month = m.group(1), int(m.group(2))
    lang = (user_lang or "zh-CN").strip()
    if lang.startswith("zh"):
        return f"{year} 年 {month:02d} 月"
    if lang.startswith("en"):
        names = _MONTH_NAMES["en"]
        if 1 <= month <= 12:
            return f"{names[month - 1]} {year}"
        return f"{year}-{month:02d}"
    if lang.startswith("vi"):
        return f"tháng {month:02d} năm {year}"
    if lang.startswith("th"):
        names = _MONTH_NAMES["th-TH"]
        if 1 <= month <= 12:
            return f"{names[month - 1]} {year}"
        return f"{year}-{month:02d}"
    return f"{year} 年 {month:02d} 月"


def _conflict_groups(chunks: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    groups: dict[str, list[dict[str, Any]]] = {}
    for c in chunks:
        g = c.get("conflict_group")
        if g:
            groups.setdefault(str(g), []).append(c)
    return groups


def compose_deterministic(
    chunks: list[dict[str, Any]],
    user_lang: str,
    *,
    access_level: str = "public",
    prefer_pois: frozenset[str] | set[str] | None = None,
) -> dict[str, Any]:
    """从 chunks 原文确定性拼装答案（不调 LLM）。

    `prefer_pois`（Task 4 POI 绑定）：问句明确指向某 POI 时，优先只在该 POI 的
    chunk 里拼装（检索里存在时），避免把相邻景点的票价/时间拼进答案。

    Returns:
        与 `validate_rag_output` 同协议的 dict：answer / intent_type / confidence /
        citations / missing_info / follow_up_suggestions。citations 由代码从 chunk
        自动填充（chunk_id / doc_title / used_fact），模型给错或漏给都覆盖。
    """
    lang = (user_lang or "zh-CN").strip()
    tpl = _tpl(lang)
    if not chunks:
        return {
            "answer": "", "intent_type": "信息不足", "confidence": 0.0,
            "citations": [], "missing_info": ["无检索结果"],
            "follow_up_suggestions": [],
        }

    # POI 优先过滤：问句目标的 chunk 存在时，只用这些 chunk 拼装（保持检索排序）。
    if prefer_pois:
        target = [c for c in chunks if (c.get("poi_name_zh") or "") in prefer_pois]
        if target:
            chunks = target

    conflict = _conflict_groups(chunks)
    conflict_groups = [g for g in conflict.values() if len(g) >= 2]

    def _cite(c: dict[str, Any]) -> dict[str, str]:
        fact = _chunk_body(c, lang)[:80] or str(c.get("content") or "")[:80]
        return {
            "chunk_id": str(c.get("chunk_id") or ""),
            "doc_title": str(c.get("doc_title") or ""),
            "used_fact": fact,
        }

    if conflict_groups:
        top = conflict_groups[0]
        bodies = []
        for c in top:
            body = _chunk_body(c, lang)
            if body:
                bodies.append(f"{body} [来源: {c.get('doc_title') or ''}]")
        answer = tpl["conflict_head"] + "\n" + "\n".join(bodies) + "\n" + tpl["conflict_tail"]
        return {
            "answer": answer, "intent_type": "部分可回答", "confidence": 0.6,
            "citations": [_cite(c) for c in top],
            "missing_info": ["以哪一来源为准"],
            "follow_up_suggestions": ["向景区官方确认"],
        }

    top = chunks[0]
    body = _chunk_body(top, lang)
    title = str(top.get("doc_title") or "").strip()
    answer = (tpl["prefix"] + body + " [来源: " + title + "]\n"
              + tpl["fresh"].format(date=_fresh_date(chunks, lang)))
    return {
        "answer": answer, "intent_type": "可回答", "confidence": 0.85,
        "citations": [_cite(top)],
        "missing_info": [],
        "follow_up_suggestions": [],
    }


def clamp_confidence(intent_type: str, confidence: float) -> float:
    """按 intent_type 置信度区间夹取（Task 4：不靠模型自由决定）。"""
    from app.agent.rag_generation import CONFIDENCE_BANDS

    band = CONFIDENCE_BANDS.get(intent_type)
    if not band:
        return max(0.0, min(1.0, float(confidence)))
    lo, hi = band
    return max(lo, min(hi, float(confidence)))
