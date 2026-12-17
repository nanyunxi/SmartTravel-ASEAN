"""问答答案缓存（改造任务 3）。

键 = qa:v1:{locale}:{归一化问题}:{台账指纹}
指纹 = active 条数 + max(fetched_at)；台账一变指纹即变，无需手动清缓存。
**禁止把 conversation_id / slots 写进键**——答案只依赖台账与语言，可跨会话复用。

复用 core.kv（Redis 不可用自动降级字典），不重写缓存基础设施。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Callable

from sqlalchemy.orm import Session

from app.core import kv
from app.models import FactRecord

ANSWER_TTL_S = 3600


def fingerprint(db: Session) -> str:
    """台账指纹：active 条数 + 最新 fetched_at；DB 不可用返回 'na'（不崩）。"""
    try:
        row = db.query(FactRecord).filter(FactRecord.status == "active").order_by(
            FactRecord.fetched_at.desc()
        ).first()
        if row is None:
            return "0:"
        count = db.query(FactRecord).filter(FactRecord.status == "active").count()
        fetched: datetime | None = row.fetched_at
        stamp = fetched.isoformat() if fetched is not None else ""
        return f"{count}:{stamp}"
    except Exception:
        return "na"


def answer_key(locale: str, question: str, fp: str) -> str:
    from app.agent.qa_router import normalize_question

    return f"qa:v1:{locale}:{normalize_question(question)}:{fp}"


def cached_answer(
    db: Session,
    *,
    locale: str,
    question: str,
    producer: Callable[[], dict[str, Any] | None],
) -> tuple[dict[str, Any] | None, bool]:
    """命中缓存直接返回 (payload, True)；未命中调 producer 写缓存后返回 (payload, False)。

    producer 返回 None 表示无命中 / 无数据——同样缓存，避免对台账没有的景点反复查库。
    """
    fp = fingerprint(db)
    key = answer_key(locale, question, fp)
    hit = kv.get(key)
    if hit is not None:
        payload = dict(hit)
        payload["cache_hit"] = True
        return payload, True
    try:
        payload = producer()
    except Exception:
        payload = None
    if payload is None:
        payload = {"text": "", "citations": [], "answer_source": "none"}
    stored = dict(payload)
    stored.pop("cache_hit", None)
    kv.set_ex(key, stored, ANSWER_TTL_S)
    return payload, False
