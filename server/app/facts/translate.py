"""出处译文工具 `translate_fact`（设计文档 §9.2 / §10.4，M2 翻译线）。

铁律：**只译措辞，不改数字**。译文中的数字必须与中文原文逐一比对，任一不一致即
回退中文原文、状态置 `missing` 并标"译文待校对"。

- 缓存：`fact_records.translations[locale] = {quote, answer, status, reviewed_by}`
- 降级：模型不可用 / 超时 → 返回中文原文 + `TRANSLATION_UNAVAILABLE` 警告，**不阻断行程**。
- 泰语内容层回退 en（§10.1）。
"""
from __future__ import annotations

import re
import uuid
from typing import Any

from sqlalchemy.orm import Session

from app.llm.agent import complete
from app.models import AuditLog, FactRecord

_NUMBER_RE = re.compile(r"\d+(?:[.,]\d+)*(?::\d{1,2})?")

_PROMPT = (
    "把下面这段中文出处翻译成 {locale}。只翻译措辞，不要增删信息。\n"
    "票价、时刻、时长、距离等数字必须原样保留，不得改写或换算。\n"
    "只输出译文本身，不要解释。\n\n原文：\n{text}"
)


def _normalize_numbers(text: str) -> list[str]:
    out: list[str] = []
    for raw in _NUMBER_RE.findall(text or ""):
        cleaned = raw.replace(",", "")
        try:
            val = float(cleaned)
            out.append(str(int(val)) if val.is_integer() else cleaned)
        except ValueError:
            out.append(cleaned)
    return sorted(out)


def _numbers_match(original: str, translated: str) -> bool:
    return _normalize_numbers(original) == _normalize_numbers(translated)


def effective_locale(locale: str) -> str:
    return "en" if locale == "th-TH" else locale


def get_cached(db: Session, rec: FactRecord, locale: str) -> dict[str, Any] | None:
    return (rec.translations or {}).get(locale)


async def translate_fact(
    db: Session,
    fact_id: int,
    locale: str,
    *,
    user_id: int | None = None,
) -> dict[str, Any]:
    """返回 `{fact_id, locale, translated_text, status, warning, numbers_checked}`。

    命中缓存直接返回；无缓存调模型；数字守卫不过则回退原文并置 missing。
    """
    rec = db.get(FactRecord, fact_id)
    if rec is None:
        return {"fact_id": fact_id, "locale": locale, "translated_text": "", "status": "missing", "warning": "FACT_NOT_FOUND"}

    eff = effective_locale(locale)
    cached = get_cached(db, rec, eff)
    if cached and cached.get("quote"):
        return {
            "fact_id": fact_id, "locale": locale, "translated_text": cached["quote"],
            "status": cached.get("status", "machine"), "warning": None, "numbers_checked": True,
        }

    source = rec.source_quote or rec.answer_text or ""
    if not source:
        return {"fact_id": fact_id, "locale": locale, "translated_text": "", "status": "missing", "warning": "NO_SOURCE_TEXT"}

    try:
        translated, _usage = await complete([{"role": "user", "content": _PROMPT.format(locale=eff, text=source)}])
    except Exception:
        # 降级：只显示中文原文，不阻断（§13）
        return {
            "fact_id": fact_id, "locale": locale, "translated_text": source,
            "status": "missing", "warning": "TRANSLATION_UNAVAILABLE", "numbers_checked": True,
        }

    if not _numbers_match(source, translated):
        # 数字守卫不过 → 回退原文并标注待校对
        rec.translations = {**(rec.translations or {}), eff: {"quote": "", "answer": "", "status": "missing", "reviewed_by": None}}
        db.flush()
        return {
            "fact_id": fact_id, "locale": locale, "translated_text": source,
            "status": "missing", "warning": "TRANSLATION_NUMBER_MISMATCH", "numbers_checked": True,
        }

    payload = {"quote": translated, "answer": "", "status": "machine", "reviewed_by": None}
    rec.translations = {**(rec.translations or {}), eff: payload}
    db.flush()
    db.add(AuditLog(actor_id=user_id, action="translate_fact", target_type="fact_records",
                    target_id=str(rec.id), payload={"locale": locale, "status": "machine", "request_id": f"req_{uuid.uuid4().hex[:12]}"}))
    return {
        "fact_id": fact_id, "locale": locale, "translated_text": translated,
        "status": "machine", "warning": None, "numbers_checked": True,
    }


def mark_reviewed(db: Session, fact_id: int, locale: str, reviewer_id: int | None) -> None:
    rec = db.get(FactRecord, fact_id)
    if rec is None:
        return
    eff = effective_locale(locale)
    cached = {**(rec.translations or {}).get(eff, {}), "status": "reviewed", "reviewed_by": str(reviewer_id) if reviewer_id else None}
    rec.translations = {**(rec.translations or {}), eff: cached}
    db.add(AuditLog(actor_id=reviewer_id, action="fact_reviewed", target_type="fact_records",
                    target_id=str(rec.id), payload={"locale": locale}))
    db.flush()


def invalidate_translation(db: Session, rec: FactRecord, locale: str | None = None) -> None:
    """台账更新后删除对应语种缓存（§5.3 / M2）。"""
    if locale is None:
        rec.translations = {}
        return
    rec.translations = {k: v for k, v in (rec.translations or {}).items() if k != locale}
