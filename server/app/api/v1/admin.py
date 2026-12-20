"""admin 接口（设计文档 §12 / §7.3）。

- CSV/Markdown 导入（导入即拒，不做静默修正，§12.2）。
- 事实台账：列表 / 编辑 / 复审 / 下线；所有写操作落 audit_log。
- POI 维护。
- 反馈复核：采纳时回写 fact_records，user 来源最高 reference（§12.4 防污染）。
- 评测：创建/查询跑批（§15.2）。
"""
from __future__ import annotations

import base64
import csv
import io
import json
from datetime import UTC, date, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, Query, UploadFile
from sqlalchemy.orm import Session

from app.agent.memory import MemoryService
from app.api.deps import get_admin
from app.core import clock
from app.core.db import get_db
from app.core.errors import ApiError
from app.core.logging import log, request_id_var, setup_logging  # noqa: F401
from app.models import AuditLog, EvalRun, FactFeedback, FactRecord, FactSource, ImportBatch, Poi, User
from app.schemas.admin import EvalRunIn, FactPatchIn, FactReviewIn, FeedbackReviewIn, PoiPatchIn

router = APIRouter(prefix="/admin", tags=["admin"])

CSV_HEADER = ["fact_key", "category", "poi_amap_id", "question", "answer_value", "answer_text", "source_title", "publisher", "source_url", "source_quote", "locator", "fetched_at", "valid_until", "review_due_at", "verified_level", "constraint_grade", "conflict_group"]
CATEGORIES = {"ticket", "hours", "taboo", "transfer", "market"}
GRADES = {"hard", "reference", "blocked"}
SOURCE_TYPES = {"official", "standard", "media", "user", "ota", "ugc"}


def _parse_date(value: str | None) -> date | None:
    if not value:
        return None
    return date.fromisoformat(value.strip())


# ---------------- 导入 ----------------

@router.post("/imports")
async def upload_import(file: UploadFile, db: Session = Depends(get_db), admin: User = Depends(get_admin)) -> dict:
    raw = await file.read()
    try:
        text_data = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        # 非 UTF-8 文件原先会直接 500，这里转成可读的业务错误
        raise ApiError("IMPORT_SCHEMA_ERROR", "文件编码必须是 UTF-8") from None
    filename = file.filename or "upload.csv"
    errors: list[dict] = []
    ok_rows: list[dict] = []
    skipped: list[dict] = []
    seen_keys: dict[str, str] = {}  # fact_key -> source_url（首次出现）

    reader = csv.DictReader(io.StringIO(text_data))
    if reader.fieldnames is None or [h.strip() for h in reader.fieldnames] != CSV_HEADER:
        raise ApiError("IMPORT_SCHEMA_ERROR", "CSV 表头与 17 列定义不符，整批拒绝", {"expected": CSV_HEADER, "got": reader.fieldnames})

    known_amap = {row.amap_id for row in db.query(Poi).filter(Poi.amap_id.isnot(None)).all() if row.amap_id}

    for idx, row in enumerate(reader, start=2):
        row_errors: list[dict] = []

        def get(k: str, _row=row) -> str:
            return (_row.get(k) or "").strip()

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

        # 同键去重：同键同源（source_url 非空且相同）视为重复行，跳过且不计错误；
        # 同键异源（含 source_url 为空的不同行）进 conflict 组，照常入库。
        key = get("fact_key")
        conflict = False
        if key and not row_errors:
            prev_url = seen_keys.get(key)
            cur_url = get("source_url")
            if prev_url is not None and prev_url and cur_url and prev_url == cur_url:
                skipped.append({"row": idx, "field": "fact_key", "message": "同 fact_key 且同来源，跳过"})
                seen_keys[key] = cur_url
                continue
            if prev_url is not None:
                conflict = True
                row["conflict_group"] = row.get("conflict_group") or key
            seen_keys[key] = cur_url

        if row_errors:
            errors.extend(row_errors)
            continue
        ok_rows.append({k: row.get(k) or "" for k in CSV_HEADER} | ({"__conflict": "1"} if conflict else {}))

    # 冲突组：同一 fact_key 出现多行即视为冲突组（CSV 已带 conflict_group 时优先用它）
    key_counts: dict[str, int] = {}
    for r in ok_rows:
        key_counts[r["fact_key"]] = key_counts.get(r["fact_key"], 0) + 1
    conflict_keys = {k for k, n in key_counts.items() if n > 1}

    batch = ImportBatch(
        filename=filename, kind="csv",
        row_count=len(ok_rows) + len(skipped) + len({e["row"] for e in errors}),
        ok_count=len(ok_rows) if not errors else 0, error_count=len(errors),
        errors={"items": errors[:200]},
    )
    db.add(batch)

    if errors:
        db.flush()  # 留痕但不落 facts
        return {"batch_id": batch.id, "ok": False, "ok_count": 0, "error_count": len(errors), "errors": errors[:20]}

    # FIX-17：原实现每行 FactSource 单独 flush()，200 行 CSV 就是 200 次往返。
    # 改为"批量 add → 一次 flush 拿 id → 批量 add 记录"，全程最多 2 次 flush。
    srcs: list[FactSource] = []
    for r in ok_rows:
        src = FactSource(title=r["source_title"], publisher=r["publisher"] or None, url=r["source_url"] or None,
                         source_type="official", fetched_at=datetime.now(UTC))
        db.add(src)
        srcs.append(src)
    if srcs:
        db.flush()  # 一次拿齐所有 src.id

    # POI amap_id → id 映射：一次查询，避免逐行 query（原实现每行一次 SELECT）
    amap_ids = {r["poi_amap_id"] for r in ok_rows if r["poi_amap_id"]}
    poi_map: dict[str, int] = {}
    if amap_ids:
        for p in db.query(Poi).filter(Poi.amap_id.in_(amap_ids)).all():
            # FIX-20：amap_id 可空（Poi.amap_id 是 nullable 列），None 键没有意义。
            if p.amap_id is None:
                continue
            poi_map[p.amap_id] = p.id

    for r, src in zip(ok_rows, srcs):
        poi_id = poi_map.get(r["poi_amap_id"]) if r["poi_amap_id"] else None
        # FIX-20：_parse_date 返回 date | None。fetched_at 是 CSV 必填项（第 72 行已校验
        # 非空、第 91 行已校验格式），所以走到这里的 ok_rows 一定解析得出日期；
        # 这里显式兜底成今天，既满足类型也避免"必填项却可能为 None"的静默隐患。
        fetched_date = _parse_date(r["fetched_at"]) or clock.today()
        rec = FactRecord(
            fact_key=r["fact_key"], category=r["category"], poi_id=poi_id,
            question=r["question"], answer_value=json.loads(r["answer_value"]) if r["answer_value"] else None,
            answer_text=r["answer_text"], source_id=src.id, source_quote=r["source_quote"],
            locator=r["locator"] or None,
            fetched_at=datetime.combine(fetched_date, datetime.min.time(), tzinfo=UTC),
            valid_until=_parse_date(r["valid_until"]), review_due_at=_parse_date(r["review_due_at"]),
            verified_level=r["verified_level"], constraint_grade=r["constraint_grade"],
            conflict_group=r["conflict_group"] or (r["fact_key"] if r["fact_key"] in conflict_keys else None),
            status="active", translations={},
        )
        db.add(rec)

    db.add(AuditLog(actor_id=getattr(admin, "id", None), action="import", target_type="import_batches", target_id=str(batch.id), payload={"rows": len(ok_rows)}))
    return {"batch_id": batch.id, "ok": True, "ok_count": len(ok_rows), "error_count": 0}


@router.get("/imports")
def list_imports(db: Session = Depends(get_db), _admin: User = Depends(get_admin)) -> list[dict]:
    rows = db.query(ImportBatch).order_by(ImportBatch.id.desc()).limit(50).all()
    return [{"id": b.id, "filename": b.filename, "kind": b.kind, "row_count": b.row_count, "ok_count": b.ok_count, "error_count": b.error_count, "created_at": str(b.created_at)} for b in rows]


# ---------------- 事实台账 ----------------

def _fact_out(rec: FactRecord, sources: dict[int, FactSource] | None = None) -> dict[str, Any]:
    src = (sources or {}).get(rec.source_id)
    return {
        "id": rec.id, "fact_key": rec.fact_key, "category": rec.category, "poi_id": rec.poi_id,
        "question": rec.question, "answer_value": rec.answer_value, "answer_text": rec.answer_text,
        "source_quote": rec.source_quote, "locator": rec.locator,
        "fetched_at": rec.fetched_at.date().isoformat(),
        "valid_until": rec.valid_until.isoformat() if rec.valid_until else None,
        "review_due_at": rec.review_due_at.isoformat() if rec.review_due_at else None,
        "status": rec.status, "conflict_group": rec.conflict_group, "verified_level": rec.verified_level,
        "constraint_grade": rec.constraint_grade, "translations": rec.translations or {},
        "source": ({"title": src.title, "publisher": src.publisher, "url": src.url, "source_type": src.source_type} if src else None),
    }


def _cursor_decode(cursor: str | None) -> int:
    if not cursor:
        return 0
    try:
        return int(base64.urlsafe_b64decode(cursor.encode()).decode())
    except Exception:
        return 0


def _cursor_encode(offset: int, limit: int, total: int) -> str | None:
    if offset + limit >= total:
        return None
    return base64.urlsafe_b64encode(str(offset + limit).encode()).decode()


@router.get("/facts")
def list_facts(
    q: str | None = Query(default=None),
    status: str | None = Query(default=None),
    review_due_before: str | None = Query(default=None),
    cursor: str | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
    _admin: User = Depends(get_admin),
) -> dict:
    offset = _cursor_decode(cursor)
    q_ = db.query(FactRecord)
    if status:
        q_ = q_.filter(FactRecord.status == status)
    if review_due_before:
        q_ = q_.filter(FactRecord.review_due_at <= _parse_date(review_due_before))
    if q:
        q_ = q_.filter((FactRecord.fact_key.ilike(f"%{q}%")) | (FactRecord.question.ilike(f"%{q}%")))
    total = q_.count()
    rows = q_.order_by(FactRecord.review_due_at.nullslast(), FactRecord.id).offset(offset).limit(limit).all()
    sources = {s.id: s for s in db.query(FactSource).filter(FactSource.id.in_({r.source_id for r in rows})).all()} if rows else {}
    return {"items": [_fact_out(r, sources) for r in rows], "next_cursor": _cursor_encode(offset, limit, total)}


@router.patch("/facts/{fact_id}")
def patch_fact(
    fact_id: int,
    body: FactPatchIn,
    db: Session = Depends(get_db),
    admin: User = Depends(get_admin),
) -> dict:
    rec = db.get(FactRecord, fact_id)
    if rec is None:
        raise ApiError("NOT_FOUND", "事实不存在")
    # exclude_unset：只改调用方显式传入的字段（保持原"in body"语义）
    patch = body.model_dump(exclude_unset=True)
    if "answer_value" in patch:
        rec.answer_value = patch["answer_value"]
    if "answer_text" in patch:
        rec.answer_text = patch["answer_text"]
    if "source_quote" in patch:
        # 长度已由 FactPatchIn.source_quote 的 min_length=15 保证
        rec.source_quote = patch["source_quote"]
    if "valid_until" in patch:
        rec.valid_until = _parse_date(patch["valid_until"])
    if "review_due_at" in patch:
        rec.review_due_at = _parse_date(patch["review_due_at"])
    db.add(AuditLog(actor_id=admin.id, action="fact_update", target_type="fact_records", target_id=str(fact_id), payload={}))
    db.flush()
    return _fact_out(rec)


@router.post("/facts/{fact_id}/review")
def review_fact(
    fact_id: int,
    body: FactReviewIn | None = None,
    db: Session = Depends(get_db),
    admin: User = Depends(get_admin),
) -> dict:
    rec = db.get(FactRecord, fact_id)
    if rec is None:
        raise ApiError("NOT_FOUND", "事实不存在")
    if body is not None and body.review_due_at:
        rec.review_due_at = _parse_date(body.review_due_at)
    else:
        rec.review_due_at = clock.today() + timedelta(days=180)
    if body is not None and body.refetched:
        rec.fetched_at = datetime.now(UTC)
    rec.status = "active"
    db.add(AuditLog(actor_id=admin.id, action="fact_review", target_type="fact_records", target_id=str(fact_id), payload={"review_due_at": str(rec.review_due_at)}))
    db.flush()
    return _fact_out(rec)


@router.post("/facts/{fact_id}/offline")
def offline_fact(
    fact_id: int,
    db: Session = Depends(get_db),
    admin: User = Depends(get_admin),
) -> dict:
    rec = db.get(FactRecord, fact_id)
    if rec is None:
        raise ApiError("NOT_FOUND", "事实不存在")
    rec.status = "offline"
    db.add(AuditLog(actor_id=admin.id, action="fact_offline", target_type="fact_records", target_id=str(fact_id), payload={}))
    db.flush()
    return _fact_out(rec)


# ---------------- POI 维护 ----------------

def _poi_out(p: Poi) -> dict[str, Any]:
    return {
        "id": p.id, "amap_id": p.amap_id, "name_zh": p.name_zh, "name_vi": p.name_vi, "name_en": p.name_en,
        "category": p.category, "lat": float(p.lat), "lng": float(p.lng), "address_zh": p.address_zh,
        "open_windows": p.open_windows, "ticket": p.ticket, "stay_minutes": p.stay_minutes,
        "walk_intensity": p.walk_intensity, "lang_service": p.lang_service, "status": p.status,
    }


@router.get("/pois")
def list_pois(
    q: str | None = Query(default=None),
    limit: int = Query(default=200, ge=1, le=500),
    db: Session = Depends(get_db),
    _admin: User = Depends(get_admin),
) -> list[dict]:
    q_ = db.query(Poi)
    if q:
        q_ = q_.filter(Poi.name_zh.ilike(f"%{q}%"))
    return [_poi_out(p) for p in q_.order_by(Poi.id).limit(limit).all()]


@router.patch("/pois/{poi_id}")
def patch_poi(
    poi_id: int,
    body: PoiPatchIn,
    db: Session = Depends(get_db),
    admin: User = Depends(get_admin),
) -> dict:
    p = db.get(Poi, poi_id)
    if p is None:
        raise ApiError("NOT_FOUND", "POI 不存在")
    # 类型与范围（stay_minutes 1–600、walk_intensity 1–3、status 枚举）已由模型保证
    patch = body.model_dump(exclude_unset=True)
    if "name_vi" in patch:
        p.name_vi = patch["name_vi"]
    if "name_en" in patch:
        p.name_en = patch["name_en"]
    if "stay_minutes" in patch:
        p.stay_minutes = patch["stay_minutes"]
    if "walk_intensity" in patch:
        p.walk_intensity = patch["walk_intensity"]
    if "lang_service" in patch:
        p.lang_service = patch["lang_service"]
    if "status" in patch:
        p.status = patch["status"]
    db.add(AuditLog(actor_id=admin.id, action="poi_update", target_type="pois", target_id=str(poi_id), payload={}))
    db.flush()
    return _poi_out(p)


# ---------------- 反馈复核 ----------------

def _feedback_out(fb: FactFeedback) -> dict[str, Any]:
    return {
        "id": fb.id, "fact_id": fb.fact_id, "itinerary_id": fb.itinerary_id, "user_id": fb.user_id,
        "kind": fb.kind, "user_value": fb.user_value, "note": fb.note, "status": fb.status,
        "reviewed_by": fb.reviewed_by,
        "reviewed_at": fb.reviewed_at.isoformat() if fb.reviewed_at else None,
        "created_at": fb.created_at.isoformat(),
    }


@router.get("/feedback")
def list_feedback(
    status: str | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
    _admin: User = Depends(get_admin),
) -> dict:
    q_ = db.query(FactFeedback)
    if status:
        q_ = q_.filter(FactFeedback.status == status)
    rows = q_.order_by(FactFeedback.created_at).limit(limit).all()
    return {"items": [_feedback_out(fb) for fb in rows], "next_cursor": None}


@router.patch("/feedback/{feedback_id}")
def review_feedback(
    feedback_id: int,
    body: FeedbackReviewIn,
    db: Session = Depends(get_db),
    admin: User = Depends(get_admin),
) -> dict:
    """采纳/驳回；采纳时回写 fact_records（§12.4）。user 来源最高 reference，不许直接升 hard。"""
    fb = db.get(FactFeedback, feedback_id)
    if fb is None:
        raise ApiError("NOT_FOUND", "反馈不存在")
    action = body.action  # 枚举已由 FeedbackReviewIn 保证
    fb.status = {"accept": "accepted", "reject": "rejected", "hold": "held"}[action]
    fb.reviewed_by = admin.id
    fb.reviewed_at = datetime.now(UTC)
    if action == "accept" and fb.fact_id:
        rec = db.get(FactRecord, fb.fact_id)
        if rec is not None:
            if fb.user_value:
                rec.answer_value = fb.user_value
            if fb.note:
                rec.answer_text = (rec.answer_text or "") + f"（用户回填：{fb.note}，待二次核实）"
            rec.fetched_at = datetime.now(UTC)
            rec.review_due_at = clock.today() + timedelta(days=180)
            if rec.constraint_grade == "hard":
                rec.constraint_grade = "reference"  # 防污染：user 来源最高 reference
    db.add(AuditLog(actor_id=admin.id, action="feedback_review", target_type="fact_feedback", target_id=str(feedback_id), payload={"action": action}))

    # 偏好校准（蓝图 §9.5）：采纳提升、驳回降低关联记忆的召回权重。
    # 此前 `MemoryService.calibrate()` 写好了却没有任何调用点，反馈闭环实际是断的
    # （fact_feedback 长期 0 条，权重调整从未执行）。这里补上唯一入口。
    # 只调 confidence，**不改事实**（§12.4 防污染）；hold 不调整。
    calibrated: dict[str, Any] = {}
    if action in ("accept", "reject"):
        try:
            calibrated = MemoryService().calibrate(db, feedback_id, action)
        except Exception:  # 校准失败不得回滚反馈本身
            calibrated = {"ok": False, "reason": "calibrate_failed"}
    db.flush()
    out = _feedback_out(fb)
    if calibrated:
        out["memory_calibration"] = calibrated
    return out


# ---------------- 评测 ----------------

@router.post("/eval/runs")
def create_eval_run(
    body: EvalRunIn,
    db: Session = Depends(get_db),
    admin: User = Depends(get_admin),
) -> dict:
    tier = body.tier  # 枚举已由 EvalRunIn 保证
    run = EvalRun(
        tier=tier, dataset_version=body.dataset_version or "v1", started_at=datetime.now(UTC),
        metrics=None, operator_id=admin.id,
    )
    db.add(run)
    db.flush()
    db.add(AuditLog(actor_id=admin.id, action="eval_run_create", target_type="eval_runs", target_id=str(run.id), payload={"tier": tier}))
    db.flush()
    return _eval_run_out(run)


@router.get("/eval/runs/{run_id}")
def get_eval_run(
    run_id: int,
    db: Session = Depends(get_db),
    _admin: User = Depends(get_admin),
) -> dict:
    run = db.get(EvalRun, run_id)
    if run is None:
        raise ApiError("NOT_FOUND", "跑批不存在")
    return _eval_run_out(run)


def _eval_run_out(run: EvalRun) -> dict[str, Any]:
    return {
        "id": run.id, "tier": run.tier, "dataset_version": run.dataset_version,
        "status": "running", "started_at": run.started_at.isoformat() if run.started_at else None,
        "finished_at": run.finished_at.isoformat() if run.finished_at else None,
        "metrics": run.metrics,
    }
