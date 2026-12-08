"""管理端写入契约（FIX-11）。

这些端点原先是裸 `body: dict` + 手工 `int()` 转换：类型错误（如 stay_minutes="abc"）
会直接 500。改为 Pydantic 模型后，非法类型由框架统一转 422 VALIDATION_ERROR，
与 SlotsIn 等既有端点行为一致。
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class FactPatchIn(BaseModel):
    """PATCH /admin/facts/{id}：全部字段可选，只改传入的。"""

    answer_value: str | None = None
    answer_text: str | None = None
    # 原文片段至少 15 字：用模型校验替代端点里的手工 len() 检查
    source_quote: str | None = Field(default=None, min_length=15)
    valid_until: str | None = None
    review_due_at: str | None = None


class FactReviewIn(BaseModel):
    """POST /admin/facts/{id}/review。"""

    review_due_at: str | None = None
    refetched: bool | None = None


class PoiPatchIn(BaseModel):
    """PATCH /admin/pois/{id}。"""

    name_vi: str | None = None
    name_en: str | None = None
    stay_minutes: int | None = Field(default=None, ge=1, le=600)
    walk_intensity: int | None = Field(default=None, ge=1, le=3)
    lang_service: bool | None = None
    status: Literal["active", "review", "offline"] | None = None


class FeedbackReviewIn(BaseModel):
    """PATCH /admin/feedback/{id}。"""

    action: Literal["accept", "reject", "hold"]


class EvalRunIn(BaseModel):
    """POST /admin/eval/runs。"""

    tier: Literal["bare", "rag", "validated"]
    dataset_version: str | None = None


class LockIn(BaseModel):
    """POST /itineraries/{id}/lock。"""

    poi_id: int = Field(ge=1)
    day_index: int = Field(ge=1, le=5)
