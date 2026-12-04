"""GET /facts：事实查询（OpenAPI 725–747 行）。

- 不传 target_locale：只返回中文原文。
- target_locale=th-TH：回退 en（§10.1 内容层不承诺泰语）。
- 译文从 fact_records.translations 原样读取；无译文 status=missing。
- 本阶段不触发翻译（translate_fact 在 M2 实现）；不静默回退到用户未选语种。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.db import get_db
from app.models import FactRecord, Poi

router = APIRouter(tags=["catalog"])

CATEGORIES = {"ticket", "hours", "taboo", "transfer", "market"}


def _fact_payload(rec: FactRecord, source: Any, target_locale: str | None) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": rec.id,
        "fact_key": rec.fact_key,
        "category": rec.category,
        "poi_id": rec.poi_id,
        "question": rec.question,
        "answer_value": rec.answer_value,
        "answer_text": rec.answer_text,
        "source_quote": rec.source_quote,
        "locator": rec.locator,
        "source": None,
        "translations": {},
    }
    if source is not None:
        data["source"] = {"title": source.title, "publisher": source.publisher, "url": source.url, "source_type": source.source_type}
    if target_locale:
        effective = "en" if target_locale == "th-TH" else target_locale
        cached = (rec.translations or {}).get(effective)
        if cached:
            data["translations"][effective] = cached
        else:
            data["translations"][effective] = {"status": "missing", "quote": "", "answer": ""}
    return data


@router.get("/facts")
def list_facts(
    fact_key: str | None = Query(default=None),
    category: str | None = Query(default=None),
    target_locale: str | None = Query(default=None, description="返回该语种译文；不传则只返回中文原文。th-TH 回退 en"),
    poi_id: int | None = Query(default=None),
    db: Session = Depends(get_db),
    _user: object = Depends(get_current_user),
) -> list[dict[str, Any]]:
    if category is not None and category not in CATEGORIES:
        raise ValueError("category 非法")  # 由全局校验处理为 500 前，先手动转
    q = db.query(FactRecord).filter(FactRecord.status == "active")
    if fact_key:
        q = q.filter(FactRecord.fact_key == fact_key)
    if category:
        q = q.filter(FactRecord.category == category)
    if poi_id is not None:
        q = q.filter(FactRecord.poi_id == poi_id)
    rows = q.order_by(FactRecord.id).limit(200).all()
    sources = {}
    if rows:
        from app.models import FactSource
        for src in db.query(FactSource).filter(FactSource.id.in_({r.source_id for r in rows})).all():
            sources[src.id] = src
    return [_fact_payload(r, sources.get(r.source_id), target_locale) for r in rows]


@router.get("/pois")
def list_pois(
    category: str | None = Query(default=None),
    keyword: str | None = Query(default=None),
    db: Session = Depends(get_db),
    _user: object = Depends(get_current_user),
) -> list[dict[str, Any]]:
    q = db.query(Poi).filter(Poi.status == "active")
    if category:
        q = q.filter(Poi.category == category)
    if keyword:
        q = q.filter(Poi.name_zh.ilike(f"%{keyword}%"))
    rows = q.order_by(Poi.id).limit(200).all()
    return [
        {
            "id": p.id, "amap_id": p.amap_id, "name_zh": p.name_zh, "name_vi": p.name_vi, "name_en": p.name_en,
            "category": p.category, "lat": float(p.lat), "lng": float(p.lng), "address_zh": p.address_zh,
            "open_windows": p.open_windows, "ticket": p.ticket, "stay_minutes": p.stay_minutes,
            "walk_intensity": p.walk_intensity, "lang_service": p.lang_service, "status": p.status,
        }
        for p in rows
    ]
