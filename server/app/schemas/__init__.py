"""Pydantic 契约层：请求/响应结构，与 OpenAPI v1.0 及前端 types.ts 对齐。"""
from app.schemas.catalog import (
    EvalRunIn,
    FactOut,
    FactPatch,
    FeedbackIn,
    FeedbackPatch,
    PoiOut,
    PoiPatch,
    ReviewIn,
)
from app.schemas.itinerary import (
    ItineraryCreate,
    ItineraryDetail,
    ReplanChangeIn,
    ReplanIn,
    ReplanResult,
    SolverStats,
    ValidatorReport,
)
from app.schemas.slots import Locale, OriginIn, PartyIn, Rhythm, SlotsIn

__all__ = [
    "Locale", "OriginIn", "PartyIn", "Rhythm", "SlotsIn",
    "ItineraryCreate", "ItineraryDetail", "ReplanChangeIn", "ReplanIn",
    "ReplanResult", "SolverStats", "ValidatorReport",
    "EvalRunIn", "FactOut", "FactPatch", "FeedbackIn", "FeedbackPatch",
    "PoiOut", "PoiPatch", "ReviewIn",
]
