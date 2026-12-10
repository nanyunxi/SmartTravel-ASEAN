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
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.core import clock, quota as _quota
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
    """无高德时的确定性估算：直线距离 × 1.4 系数（§13 降级）。

    **入参顺序是 (lng, lat)**，与 `fetch_driving_leg` 和高德 API 一致。
    `haversine_m` 的签名是 `(lat1, lng1, lat2, lng2)`，所以这里必须显式换序，
    不能写 `haversine_m(*origin, *dest)`——那样会把经度当纬度传进去
    （历史缺陷：估算路径同样算出几千公里，与实测路径一起导致 NO_FIT）。
    """
    dist = haversine_m(origin[1], origin[0], dest[1], dest[0])
    speed = PARAMS.transit_speed_m_per_min if mode == "transit" else PARAMS.walk_speed_m_per_min
    minutes = max(1, round(dist * PARAMS.estimate_detour_factor / speed))
    return LegResult(mode, minutes, int(dist), True, "estimate")


#: 高德驾车路径规划（v3）。返回实测距离与时长。
DRIVING_URL = "https://restapi.amap.com/v3/direction/driving"
#: 单次请求超时（秒）。高德偶尔慢，超过就降级估算，不拖垮整条行程生成。
_ROUTE_TIMEOUT_S = 6.0


def fetch_driving_leg(origin: tuple[float, float], dest: tuple[float, float]) -> LegResult | None:
    """调高德驾车路径规划取实测时长。失败/无 key/超时返回 None（调用方降级估算）。

    为什么需要真实路网：`estimate_leg` 用直线距离 ×1.4 除以速度，
    在山区（桂林—阳朔）会明显低估——实测驾车 73 分钟，估算会给出别的数。
    校验器把估算段标为 `unverified_segments`，行程状态因此永远停在 `unverified`，
    拿不到 `validated`。接入真实路网才能让状态如实反映"已验证"。

    参数顺序与 `estimate_leg` 一致：(lng, lat)。
    """
    key = (get_settings().amap_key or "").strip()
    if not key:
        return None
    if _quota_exceeded():
        return None
    try:
        import httpx

        with httpx.Client(timeout=_ROUTE_TIMEOUT_S) as client:
            r = client.get(DRIVING_URL, params={
                "origin": f"{origin[0]:.6f},{origin[1]:.6f}",
                "destination": f"{dest[0]:.6f},{dest[1]:.6f}",
                "key": key,
            })
            data = r.json()
    except Exception:
        return None
    if data.get("status") != "1":
        return None
    paths = (data.get("route") or {}).get("paths") or []
    if not paths:
        return None
    p0 = paths[0]
    try:
        distance_m = int(float(p0.get("distance")))
        duration_s = int(float(p0.get("duration")))
    except (TypeError, ValueError):
        return None
    if distance_m <= 0 or duration_s <= 0:
        return None
    # 计配额（真实 HTTP 才消耗）
    record_amap_call(1)
    return LegResult("driving", max(1, round(duration_s / 60)), distance_m, False, "amap")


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


def _store_leg(db: Session | None, key: str, mode: str, leg: LegResult) -> None:
    """把实测腿写入 `route_cache`（按 30 分钟桶），避免重复消耗高德配额。"""
    if db is None:
        return
    try:
        from datetime import timedelta

        now = datetime.now(timezone.utc)
        row = db.get(RouteCache, key)
        if row is None:
            db.add(RouteCache(
                cache_key=key, mode=mode, duration_s=leg.minutes * 60,
                distance_m=leg.distance_m, provider=leg.provider,
                fetched_at=now, expires_at=now + timedelta(hours=24),
            ))
        else:
            row.duration_s = leg.minutes * 60
            row.distance_m = leg.distance_m
            row.provider = leg.provider
            row.fetched_at = now
            row.expires_at = now + timedelta(hours=24)
        db.commit()
    except Exception as exc:
        # 缓存写失败不影响本次求解（只是下次还要再调一次高德），但要留日志便于排查
        import logging

        from app.core.logging import log

        log(logging.getLogger(__name__), logging.WARNING,
            "amap_cache_write_failed", err=str(exc))
        db.rollback()


def cached_driving_leg(
    db: Session | None,
    origin: tuple[float, float],
    dest: tuple[float, float],
    *,
    bucket: str | None = None,
) -> LegResult | None:
    """带缓存的高德驾车腿：先查 `route_cache`，未命中再发 HTTP 并写回。

    用于"只精修最终行程那十几条腿"的场景（`refine_legs_with_real_network`）。
    没有缓存的话，同一对点位每次生成都要重新调高德——配额按天算，
    用户反复调整需求时会被很快耗光（实测 4 城一次生成消耗 41 次）。
    """
    b = bucket or _bucket(clock.now())
    key = cache_key("driving", origin, dest, b)
    if db is not None:
        row = db.get(RouteCache, key)
        if row is not None and row.expires_at > datetime.now(timezone.utc):
            return LegResult(row.mode, int(row.duration_s or 0) // 60,
                             int(row.distance_m or 0), False, row.provider)
    leg = fetch_driving_leg(origin, dest)
    if leg is not None:
        _store_leg(db, key, "driving", leg)
    return leg


def get_route_matrix(
    db: Session,
    poi_ids: list[int],
    *,
    mode: str = "driving",
    depart_bucket: str | None = None,
    coords: dict[int, tuple[float, float]] | None = None,
    real: bool = True,
) -> dict[str, Any]:
    """返回 `{legs: {f"{a}->{b}": LegResult}, provider}`。

    两条路径：
    - **有高德 key 且未超预算**：调 `fetch_driving_leg` 取真实路网时长（`provider=amap`、
      `estimated=False`），校验器不再把它算进 `unverified_segments`。
    - 无 key / 超预算 / 请求失败：`estimate_leg` 降级（`provider=estimate`），如实标 `estimated=True`。

    缓存命中优先，避免重复消耗配额。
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
                # **单位**：`route_cache.duration_s` 存的是**秒**（见 `_store_leg`：
                # duration_s = leg.minutes * 60），而 `LegResult.minutes` 要的是**分钟**。
                # 原先直接把 duration_s 当 minutes 传进去，导致缓存命中后时长放大 60 倍
                # （实测：67km 的桂林→阳朔显示 5040 分钟 = 84 小时），
                # 求解器据此判定"当天放不下任何点"，表现为添加途径点永远 NO_FIT。
                # 这是「修了 3 次都没好」的真因：第一次请求算对了，第二次命中缓存就被放大。
                legs[f"{a}->{b}"] = LegResult(
                    row.mode, max(1, round(int(row.duration_s or 0) / 60)),
                    int(row.distance_m or 0), False, row.provider,
                )
                legs[f"{b}->{a}"] = legs[f"{a}->{b}"]
                provider = row.provider
                continue

            leg: LegResult | None = None
            if real and mode == "driving":
                leg = fetch_driving_leg(coords.get(a, (0.0, 0.0)), coords.get(b, (0.0, 0.0)))
            if leg is None:
                leg = estimate_leg(coords.get(a, (0.0, 0.0)), coords.get(b, (0.0, 0.0)), mode)
            else:
                _store_leg(db, key, mode, leg)
            legs[f"{a}->{b}"] = leg
            legs[f"{b}->{a}"] = LegResult(leg.mode, leg.minutes, leg.distance_m, leg.estimated, leg.provider)
            provider = leg.provider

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
