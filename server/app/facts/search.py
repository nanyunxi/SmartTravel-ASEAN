"""事实词法检索（设计文档 §3 / §5.3 `search_facts`）。

无 embedding、无向量库：结构化事实走精确查询，长文本走 jieba 预分词词法检索。
SQL 层按 category / poi_id / status 过滤，关键词在 Python 侧做 jieba 分词 + 子串匹配，
`search_tokens` 字段命中优先（§6.2 为 jieba 预分词结果）。
"""
from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from app.models import FactRecord

try:
    import jieba

    HAS_JIEBA = True
except ImportError:  # 无 jieba 时退化为子串匹配
    jieba = None  # type: ignore[assignment]
    HAS_JIEBA = False


def tokenize(text: str) -> list[str]:
    if not text:
        return []
    if HAS_JIEBA:
        return [t for t in jieba.lcut(text) if t.strip()]
    return [text]


def _text_blob(rec: FactRecord) -> str:
    parts = [rec.fact_key or "", rec.question or "", rec.answer_text or "", rec.source_quote or "", rec.search_tokens or ""]
    return " ".join(parts)


def search_facts(
    db: Session,
    *,
    category: str | None = None,
    keyword: str | None = None,
    poi_id: int | None = None,
    limit: int = 50,
) -> list[FactRecord]:
    q = db.query(FactRecord).filter(FactRecord.status == "active")
    if category:
        q = q.filter(FactRecord.category == category)
    if poi_id is not None:
        q = q.filter(FactRecord.poi_id == poi_id)
    rows = q.order_by(FactRecord.id).limit(limit * 4).all()

    if keyword:
        kw_tokens = tokenize(keyword)
        kw_lower = keyword.lower()
        hits: list[FactRecord] = []
        for r in rows:
            blob = _text_blob(r).lower()
            if kw_lower in blob or any(t.lower() in blob for t in kw_tokens):
                hits.append(r)
            if len(hits) >= limit:
                break
        return hits
    return rows[:limit]


def as_search_dicts(records: list[FactRecord]) -> list[dict[str, Any]]:
    return [
        {
            "id": r.id, "fact_key": r.fact_key, "category": r.category, "poi_id": r.poi_id,
            "question": r.question, "answer_value": r.answer_value, "answer_text": r.answer_text,
            "source_quote": r.source_quote, "locator": r.locator, "fetched_at": r.fetched_at.date().isoformat(),
            "constraint_grade": r.constraint_grade, "status": r.status,
        }
        for r in records
    ]
