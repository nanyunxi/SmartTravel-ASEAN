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
    # add_poi 可选时段偏好（上午/中午/晚上）：服务端据此收紧新增点位的到达窗口。
    # 合法值 morning / noon / evening；缺省 = 不限时段，由求解器自由安排。
    slot: str | None = None
    # add_poi 可选「放宽单日景点上限」：当天已达 rhythm 上限（relaxed=5）时，
    # 用户仍想加 → 上限 +2 重排。前端在 NO_FIT 后经用户确认带上此标记重试。
    relax_poi_cap: bool = False
    # add_poi 可选「换天重试」：用户指定的那天排不下时，是否允许尝试其余天。
    # 默认 False——擅自换天会让"加到第 1 天"变成"悄悄加到第 2 天"，
    # 用户不知道行程被改了哪一天。前端应在 NO_FIT 后提示
    # 「第 1 天满了，要加到第 2 天吗？」，用户确认后再带 true 重试。
    # 成功响应带 `placed_day_index` 供前端如实回显实际落位。
    allow_day_fallback: bool = False


class ReplanIn(BaseModel):
    change: ReplanChangeIn
    frozen: dict | None = None


class SuggestPlacementIn(BaseModel):
    """POST /itineraries/{id}/suggest-placement：待添加途经点的 AI 放置建议。"""
    poi_ids: list[int] = Field(default_factory=list)


class ReplanResult(BaseModel):
    itinerary_id: int
    version: int
    diff: dict
    plan: dict
    solver_stats: SolverStats | None = None
    validator_report: ValidatorReport | None = None
    note_key: str | None = None
