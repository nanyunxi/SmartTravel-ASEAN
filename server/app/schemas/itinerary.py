"""行程契约（与 OpenAPI `ItineraryDetail` / `ReplanResult` 对齐）。"""
from __future__ import annotations

from pydantic import BaseModel, Field

from app.schemas.slots import SlotsIn


class ItineraryCreate(BaseModel):
    conversation_id: int | None = None
    request: SlotsIn
    locale: str | None = None


class SolverStats(BaseModel):
    feasible: bool
    optimal: bool
    solve_ms: int
    dropped: list[str] = Field(default_factory=list)
    relaxations: list[str] = Field(default_factory=list)


class ValidatorReport(BaseModel):
    passed: bool
    verified: bool
    errors: list[dict] = Field(default_factory=list)
    warnings: list[dict] = Field(default_factory=list)
    unverified_segments: list[dict] = Field(default_factory=list)
    reference_based_stops: list[int] = Field(default_factory=list)


class ItineraryDetail(BaseModel):
    itinerary_id: int | None = None
    version: int = 1
    status: str = "draft"
    locale: str = "vi-VN"
    solver_stats: SolverStats | None = None
    validator_report: ValidatorReport | None = None
    plan: dict = Field(default_factory=dict)
    conflict_options: list[dict] = Field(default_factory=list)
    warnings: list[dict] = Field(default_factory=list)


class ReplanChangeIn(BaseModel):
    type: str
    poi_id: int | None = None
    day_index: int | None = None
    replacement_poi_id: int | None = None


class ReplanIn(BaseModel):
    change: ReplanChangeIn
    frozen: dict | None = None


class ReplanResult(BaseModel):
    itinerary_id: int
    version: int
    diff: dict
    plan: dict
    solver_stats: SolverStats | None = None
    validator_report: ValidatorReport | None = None
    note_key: str | None = None
