"""槽位契约（设计文档 §5.4，与 OpenAPI `Slots` / web `Slots` 对齐）。"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

Locale = Literal["zh-CN", "en", "vi-VN", "th-TH"]
Rhythm = Literal["relaxed", "intensive"]
Strength = Literal["normal", "weak"]


class PartyIn(BaseModel):
    adults: int = 1
    elders: int = 0
    children: int = 0


class OriginIn(BaseModel):
    """出发地无默认值：必须用户确认，否则不得进入求解（§5.4）。"""

    name: str
    name_zh: str | None = None
    lat: float
    lng: float
    poi_id: int | None = None


class SlotsIn(BaseModel):
    days: int = Field(default=1, ge=1, le=5)
    origin: OriginIn | None = None
    party: PartyIn = Field(default_factory=PartyIn)
    budget_cny: float | None = None
    diet: list[str] = Field(default_factory=list)
    interests: list[str] = Field(default_factory=list)
    rhythm: Rhythm = "relaxed"
    must_visit: list[int] = Field(default_factory=list)
    locale: Locale = "vi-VN"
    start_date: str | None = None
    start_time: str = "09:00"
    opt_in: list[str] = Field(default_factory=list)
    strength: Strength | None = None
    budget_per_day_cny: float | None = None
    # ---- 多城支持（新增，全部可选、有默认值，不破坏既有契约） ----
    #: 目标城市列表（中文城市名，如 ["桂林市", "南宁市"]）。空列表 = 由 origin 所在城市决定。
    destination: list[str] = Field(default_factory=list)
    #: 最多去几个城市。1 = 单城（向后兼容默认值）；2-3 为多城。
    max_cities: int = Field(default=1, ge=1, le=3)
    #: 住宿区域偏好（决策：只做区域级建议，不做具体酒店预订）。
    lodging_area: str | None = None
    #: 用餐偏好（决策 B：只问偏好，不问具体饭店）。
    meal_pref: list[str] = Field(default_factory=list)
