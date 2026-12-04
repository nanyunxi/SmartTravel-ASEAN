"""admin 接口：CSV/Markdown 导入（导入即拒，不做静默修正，§12.2）。

CSV 表头固定 17 列（§12.1），缺列整批拒绝。校验规则逐行落地：
必填 / 枚举 / 引用完整性 / 重复 / 日期 / 长度 / 证据分级 / 约束等级。
"""
from __future__ import annotations

import csv
import io
import json
from datetime import UTC, date, datetime

from fastapi import APIRouter, Depends, UploadFile
from sqlalchemy.orm import Session

from app.api.deps import get_admin
from app.core.db import get_db
from app.core.errors import ApiError
from app.core.logging import log, request_id_var, setup_logging  # noqa: F401
from app.models import AuditLog, FactRecord, FactSource, ImportBatch, Poi

router = APIRouter(prefix="/admin", tags=["admin"])

CSV_HEADER = ["fact_key", "category", "poi_amap_id", "question", "answer_value", "answer_text", "source_title", "publisher", "source_url", "source_quote", "locator", "fetched_at", "valid_until", "review_due_at", "verified_level", "constraint_grade", "conflict_group"]
CATEGORIES = {"ticket", "hours", "taboo", "transfer", "market"}
GRADES = {"hard", "reference", "blocked"}
SOURCE_TYPES = {"official", "standard", "media", "user", "ota", "ugc"}


def _parse_date(value: str | None) -> date | None:
    if not value:
        return None
    return date.fromisoformat(value.strip())


@router.post("/imports")
async def upload_import(file: UploadFile, db: Session = Depends(get_db), admin: object = Depends(get_admin)) -> dict:
    raw = await file.read()
    text_data = raw.decode("utf-8-sig")
    filename = file.filename or "upload.csv"
    errors: list[dict] = []
    ok_rows: list[dict] = []
    seen_keys: dict[str, str] = {}  # fact_key -> source_url

    reader = csv.DictReader(io.StringIO(text_data))
    if reader.fieldnames is None or [h.strip() for h in reader.fieldnames] != CSV_HEADER:
        raise ApiError("IMPORT_SCHEMA_ERROR", "CSV 表头与 17 列定义不符，整批拒绝", {"expected": CSV_HEADER, "got": reader.fieldnames})

    # 已知 amap_id（引用完整性）
    known_amap = {row.amap_id for row in db.query(Poi).filter(Poi.amap_id.isnot(None)).all() if row.amap_id}

    for idx, row in enumerate(reader, start=2):
        row_errors: list[dict] = []
        get = lambda k: (row.get(k) or "").strip()

        for must in ("fact_key", "category", "question", "answer_text", "source_title", "source_quote", "fetched_at"):
            if not get(must):
                row_errors.append({"row": idx, "field": must, "message": "必填缺失"})
        if get("category") not in CATEGORIES:
            row_errors.append({"row": idx, "field": "category", "message": "category 必须属于五类之一"})
        if len(get("source_quote")) < 15:
            row_errors.append({"row": idx, "field": "source_quote", "message": "原文片段不足 15 字"})
        if get("verified_level") != "A":
            row_errors.append({"row": idx, "field": "verified_level", "message": "只有 A 级可入库；B/C 整行拒绝"})
        if get("constraint_grade") not in GRADES:
            row_errors.append({"row": idx, "field": "constraint_grade", "message": "constraint_grade 非法"})
        if get("constraint_grade") == "hard" and get("source_url") and "gov" not in get("source_url") and not get("publisher"):
            row_errors.append({"row": idx, "field": "constraint_grade", "message": "hard 级要求运营方官网或政府公示来源（需 publisher）"})
        try:
            fetched = _parse_date(get("fetched_at"))
            review_due = _parse_date(get("valid_until") or None)
            if fetched and review_due and review_due < fetched:
                row_errors.append({"row": idx, "field": "valid_until", "message": "valid_until 早于 fetched_at"})
        except ValueError:
            row_errors.append({"row": idx, "field": "fetched_at", "message": "日期格式非法"})

        amap_id = get("poi_amap_id")
        if amap_id and amap_id not in known_amap:
            row_errors.append({"row": idx, "field": "poi_amap_id", "message": "POI 引用不存在且不在同批"})
        if get("answer_value"):
            try:
                json.loads(get("answer_value"))
            except json.JSONDecodeError:
                row_errors.append({"row": idx, "field": "answer_value", "message": "answer_value 不是合法 JSON"})

        key = get("fact_key")
        if key and not row_errors:
            prev_url = seen_keys.get(key)
            if prev_url == get("source_url"):
                row_errors.append({"row": idx, "field": "fact_key", "message": "同 fact_key 且同来源，跳过"})
            elif prev_url is not None:
                row_errors.append({"row": idx, "field": "fact_key", "message": "同 fact_key 不同来源，进 conflict 组", "conflict": True})
            seen_keys[key] = get("source_url")

        if row_errors:
            errors.extend(row_errors)
        else:
            ok_rows.append({k: row.get(k) or "" for k in CSV_HEADER})

    # 同 fact_key 不同来源：标记 conflict_group（保守：key 本身作为组名）
    conflict_keys = [k for k, url in seen_keys.items() if url and [r for r in ok_rows if r["fact_key"] == k] and sum(1 for r in ok_rows if r["fact_key"] == k) > 1]

    # 事务性：任一错误行 → 整批不写 facts（导入即拒），只留痕
    batch = ImportBatch(
        filename=filename, kind="csv", row_count=len(ok_rows) + len({e["row"] for e in errors}),
        ok_count=len(ok_rows) if not errors else 0, error_count=len(errors),
        errors={"items": errors[:200]},
    )
    db.add(batch)

    if errors:
        db.flush()  # 留痕但不落 facts
        return {"batch_id": batch.id, "ok": False, "ok_count": 0, "error_count": len(errors), "errors": errors[:20]}

    for r in ok_rows:
        src = FactSource(title=r["source_title"], publisher=r["publisher"] or None, url=r["source_url"] or None,
                         source_type="official", fetched_at=datetime.now(UTC))
        db.add(src)
        db.flush()
        poi = db.query(Poi).filter(Poi.amap_id == r["poi_amap_id"]).first() if r["poi_amap_id"] else None
        rec = FactRecord(
            fact_key=r["fact_key"], category=r["category"], poi_id=poi.id if poi else None,
            question=r["question"], answer_value=json.loads(r["answer_value"]) if r["answer_value"] else None,
            answer_text=r["answer_text"], source_id=src.id, source_quote=r["source_quote"],
            locator=r["locator"] or None, fetched_at=datetime.combine(_parse_date(r["fetched_at"]), datetime.min.time(), tzinfo=UTC),
            valid_until=_parse_date(r["valid_until"]), review_due_at=_parse_date(r["review_due_at"]),
            verified_level=r["verified_level"], constraint_grade=r["constraint_grade"],
            conflict_group=(r["fact_key"] if r["fact_key"] in conflict_keys else r["conflict_group"] or None),
            status="active", translations={},
        )
        db.add(rec)

    db.add(AuditLog(actor_id=getattr(admin, "id", None), action="import", target_type="import_batches", target_id=str(batch.id), payload={"rows": len(ok_rows)}))
    return {"batch_id": batch.id, "ok": True, "ok_count": len(ok_rows), "error_count": 0}


@router.get("/imports")
def list_imports(db: Session = Depends(get_db), _admin: object = Depends(get_admin)) -> list[dict]:
    rows = db.query(ImportBatch).order_by(ImportBatch.id.desc()).limit(50).all()
    return [{"id": b.id, "filename": b.filename, "kind": b.kind, "row_count": b.row_count, "ok_count": b.ok_count, "error_count": b.error_count, "created_at": str(b.created_at)} for b in rows]
