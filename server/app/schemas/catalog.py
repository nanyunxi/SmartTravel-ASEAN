"""目录 / 反馈 / 评测契约（与 OpenAPI 对应 schema 对齐）。"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


# ---------------- POI / 事实 ----------------

class PoiOut(BaseModel):
    id: int
    amap_id: str | None = None
    name_zh: str
    name_vi: str | None = None
    name_en: str | None = None
    category: str
    lat: float
    lng: float
    address_zh: str | None = None
    open_windows: dict | None = None
    ticket: dict | None = None
    stay_minutes: int = 60
    walk_intensity: int = 2
    lang_service: bool = False
    status: str = "active"
    grade: str = "reference"
    note: str | None = None


class FactOut(BaseModel):
    id: int
    fact_key: str
    category: str
    poi_id: int | None = None
    question: str
    answer_value: dict | None = None
    answer_text: str | None = None
    source_quote: str
    locator: str | None = None
    fetched_at: str
    valid_until: str | None = None
    review_due_at: str | None = None
    status: str = "active"
    conflict_group: str | None = None
    verified_level: str = "A"
    constraint_grade: str = "reference"
    translations: dict = Field(default_factory=dict)
    source: dict | None = None


# ---------------- 反馈 ----------------

class FeedbackIn(BaseModel):
    kind: Literal["wrong", "expired", "missing", "onsite_answer"]
    itinerary_id: int | None = None
    user_value: dict | None = None
    note: str | None = None
    scenic_id: str | None = None
    scenic_name: str | None = None


class FeedbackPatch(BaseModel):
    action: Literal["accept", "reject", "hold"]
    reason: str | None = None


# ---------------- 后台维护 ----------------

class PoiPatch(BaseModel):
    name_vi: str | None = None
    name_en: str | None = None
    stay_minutes: int | None = None
    walk_intensity: int | None = Field(default=None, ge=1, le=3)
    lang_service: bool | None = None
    status: Literal["active", "review", "offline"] | None = None


class FactPatch(BaseModel):
    answer_value: dict | None = None
    answer_text: str | None = None
    source_quote: str | None = None
    valid_until: str | None = None
    review_due_at: str | None = None


class ReviewIn(BaseModel):
    review_due_at: str | None = None
    refetched: bool = False


class EvalRunIn(BaseModel):
    tier: Literal["bare", "rag", "validated"]
    dataset_version: str = "v1"
    sample_size: int | None = Field(default=None, ge=10)
