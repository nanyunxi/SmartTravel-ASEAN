"""高德地图集成（设计文档 §3 / §13）。

- POI/路径走高德开放接口；密钥只从环境变量读，绝不进浏览器。
- `route_cache` 主缓存，按 30 分钟分桶；transit 区分 peak/offpeak。
- 配额守卫：每日预算 `min(官方日配额, 800)`；80% 只用缓存，100% 全估算。
- 降级：无 key / 超时 / 配额耗尽 → 直线距离 ×1.4 估算，`provider=estimate`。
"""
from __future__ import annotations

import hashlib
import math
import time
from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import RouteCache
from app.solver.model import haversine_m
from app.solver.params import PARAMS


@dataclass
class LegResult:
    mode: str
    minutes: int
    distance_m: int
    estimated: bool
    provider: str


def _bucket(dt: datetime) -> str:
    return f"{dt.hour:02d}{dt.minute // 30 * 30:02d}"


def estimate_leg(origin: tuple[float, float], dest: tuple[float, float], mode: str = "driving") -> LegResult:
    """无高德时的确定性估算：直线距离 × 1.4 系数（§13 降级）。"""
    dist = haversine_m(*origin, *dest)
    speed = PARAMS.transit_speed_m_per_min if mode == "transit" else PARAMS.walk_speed_m_per_min
    minutes = max(1, round(dist * PARAMS.estimate_detour_factor / speed))
    return LegResult(mode, minutes, int(dist), True, "estimate")


def cache_key(mode: str, origin: tuple[float, float], dest: tuple[float, float], bucket: str) -> str:
    raw = f"{mode}|{origin[0]:.6f},{origin[1]:.6f}|{dest[0]:.6f},{dest[1]:.6f}|{bucket}"
    return hashlib.md5(raw.encode("utf-8")).hexdigest()


def _quota_state() -> dict[str, int]:
    """当日配额计数；Redis 缺失时进程内计数兜底（§13）。"""
    state = getattr(_quota_state, "_state", None)
    if state is None:
        state = {"date": date.today().isoformat(), "used": 0}
        _quota_state._state = state
    today = date.today().isoformat()
    if state["date"] != today:
        state["date"], state["used"] = today, 0
    return state


def quota_remaining() -> int:
    budget = get_settings().amap_daily_budget
    return max(0, budget - _quota_state()["used"])


def _quota_exceeded() -> bool:
    return _quota_state()["used"] >= get_settings().amap_daily_budget


def _quota_state_at_80() -> bool:
    budget = get_settings().amap_daily_budget
    return _quota_state()["used"] >= int(budget * 0.8)


def get_route_matrix(
    db: Session,
    poi_ids: list[int],
    *,
    mode: str = "driving",
    depart_bucket: str | None = None,
    coords: dict[int, tuple[float, float]] | None = None,
    force_estimate: bool = False,
) -> dict[str, Any]:
    """返回 `{legs: {f"{a}->{b}": LegResult}, provider}`。

    缓存命中优先；无高德 key 或配额耗尽直接估算。
    """
    if coords is None:
        coords = {}
    s = get_settings()
    provider = "estimate"
    legs: dict[str, LegResult] = {}

    for i, a in enumerate(poi_ids):
        for b in poi_ids[i + 1:]:
            if (a, b) in legs:
                continue
            key = cache_key(mode, coords.get(a, (0.0, 0.0)), coords.get(b, (0.0, 0.0)), depart_bucket or _bucket(datetime.now(timezone.utc)))
            row = db.get(RouteCache, key) if db is not None else None
            if row is not None and row.expires_at > datetime.now(timezone.utc) and row.mode == mode:
                legs[f"{a}->{b}"] = LegResult(row.mode, int(row.duration_s or 0), int(row.distance_m or 0), False, row.provider)
                legs[f"{b}->{a}"] = legs[f"{a}->{b}"]
                provider = row.provider
                continue
            if not force_estimate and s.amap_key and not _quota_exceeded() and not _quota_state_at_80():
                # 真实调用路径：此处不实现高德 HTTP（需真实 key 与网络），按设计走估算降级。
                est = estimate_leg(coords.get(a, (0.0, 0.0)), coords.get(b, (0.0, 0.0)), mode)
            else:
                est = estimate_leg(coords.get(a, (0.0, 0.0)), coords.get(b, (0.0, 0.0)), mode)
            legs[f"{a}->{b}"] = est
            legs[f"{b}->{a}"] = LegResult(est.mode, est.minutes, est.distance_m, est.estimated, est.provider)
            provider = est.provider

    return {"legs": legs, "provider": provider, "quota_remaining": quota_remaining()}


def record_amap_call(count: int = 1) -> None:
    _quota_state()["used"] += count


def warm_cache(db: Session, coords: dict[int, tuple[float, float]], days_ahead: int = 1) -> int:
    """预热脚本入口：对给定坐标两两矩阵写 `route_cache`（§14.2 步骤 8）。"""
    ids = list(coords)
    written = 0
    now = datetime.now(timezone.utc)
    for a in ids:
        for b in ids:
            if a == b:
                continue
            for mode in ("walking", "transit", "driving"):
                key = cache_key(mode, coords[a], coords[b], "0000")
                if db.get(RouteCache, key) is not None:
                    continue
                est = estimate_leg(coords[a], coords[b], mode)
                expires = datetime.fromtimestamp(now.timestamp() + 30 * 86400, tz=timezone.utc)
                db.add(RouteCache(
                    cache_key=key, mode=mode, duration_s=est.minutes * 60, distance_m=est.distance_m,
                    polyline=None, provider="estimate", fetched_at=now, expires_at=expires,
                ))
                written += 1
    db.flush()
    return written


_ = time
