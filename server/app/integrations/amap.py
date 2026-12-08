"""高德地图集成（设计文档 §3 / §13）。

**当前状态：路径规划 HTTP 尚未接入，所有 leg 一律走确定性估算（`provider=estimate`）。**
本模块保留缓存表、配额计数与估算降级的完整骨架，接真实高德时按下方注释启用。

- `route_cache` 主缓存，按 30 分钟分桶；transit 区分 peak/offpeak。
- 配额守卫（接真实 HTTP 后启用）：每日预算 `min(官方日配额, 800)`；80% 只用缓存，100% 全估算。
  计数落 Redis（`quota.daily_incr`），多 worker 共享同一份预算；仅 Redis 不可用时降级进程内计数。
- 降级：无 key / 超时 / 配额耗尽 → 直线距离 ×1.4 估算，`provider=estimate`。
"""
from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.core import clock
from app.core import quota as _quota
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


def _quota_key() -> str:
    """当日计数键；日键与 TTL 同按项目时区（见 quota.daily_incr）。"""
    return f"amap:calls:{clock.today_iso()}"


def _quota_used() -> int:
    """当日已用次数。Redis 计数，所有 worker 共享；Redis 缺失时才是进程内计数。"""
    return _quota.daily_incr(_quota_key(), 0)


def quota_remaining() -> int:
    budget = get_settings().amap_daily_budget
    return max(0, budget - _quota_used())


def _quota_exceeded() -> bool:
    return _quota_used() >= get_settings().amap_daily_budget


def _quota_state_at_80() -> bool:
    """是否已达日预算 80%（接真实高德 HTTP 后启用：80% 只用缓存、100% 全估算）。

    当前估算路径不消耗配额，本函数暂无运行时调用点，保留供真实 HTTP 接入时使用。
    """
    budget = get_settings().amap_daily_budget
    return _quota_used() >= int(budget * 0.8)


def get_route_matrix(
    db: Session,
    poi_ids: list[int],
    *,
    mode: str = "driving",
    depart_bucket: str | None = None,
    coords: dict[int, tuple[float, float]] | None = None,
) -> dict[str, Any]:
    """返回 `{legs: {f"{a}->{b}": LegResult}, provider}`。

    当前实现只有**估算**一条路径（§13 降级）：真实高德 HTTP 尚未接入，
    因此不存在"有 key 走 HTTP / 无 key 走估算"的分支——原 `force_estimate`
    参数与两个逐字相同的分支已删除，避免造成"已接真实矩阵"的误解。
    缓存命中优先；未命中时一律 `estimate_leg`，`provider=estimate`。
    """
    if coords is None:
        coords = {}
    provider = "estimate"
    legs: dict[str, LegResult] = {}

    for i, a in enumerate(poi_ids):
        for b in poi_ids[i + 1:]:
            if (a, b) in legs:
                continue
            # 出发时段按项目时区分桶（桂林本地的高峰/平峰）
            key = cache_key(mode, coords.get(a, (0.0, 0.0)), coords.get(b, (0.0, 0.0)), depart_bucket or _bucket(clock.now()))
            row = db.get(RouteCache, key) if db is not None else None
            if row is not None and row.expires_at > datetime.now(timezone.utc) and row.mode == mode:
                legs[f"{a}->{b}"] = LegResult(row.mode, int(row.duration_s or 0), int(row.distance_m or 0), False, row.provider)
                legs[f"{b}->{a}"] = legs[f"{a}->{b}"]
                provider = row.provider
                continue
            est = estimate_leg(coords.get(a, (0.0, 0.0)), coords.get(b, (0.0, 0.0)), mode)
            legs[f"{a}->{b}"] = est
            legs[f"{b}->{a}"] = LegResult(est.mode, est.minutes, est.distance_m, est.estimated, est.provider)
            provider = est.provider

    return {"legs": legs, "provider": provider, "quota_remaining": quota_remaining()}


def record_amap_call(count: int = 1) -> int:
    """记入当日高德调用次数，返回当日累计（所有 worker 共享）。

    接真实高德 HTTP 时启用：应在发起请求**之前**调用以预占预算，并发下才不会超支。
    当前估算路径不消耗配额，本函数暂无运行时调用点（保留给真实 HTTP 接入）。
    """
    return _quota.daily_incr(_quota_key(), count)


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
