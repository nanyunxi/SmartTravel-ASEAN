"""时间链计算器（设计文档 §5.1 TimeChainScheduler）。

**唯一职责**：把「已排序的 stops + 停留时长」推成**链式时间**。
到达/离开时刻只能由本模块写入，LLM 与模板一律不得产出时间戳（§4.1 不变量 4）。

链式公式（§4.1 不变量 1）：
    arrive = prev_depart + leg.minutes + entry_buffer(stop)
    depart = arrive + stay_min
    当日首站 prev_depart = day_start，prev = 当日住宿锚点

为什么必须集中在这里：改造前每个环节各拼各的时间（求解器算一遍、`_build_plan`
再算一遍、模板又拼一遍），三处口径一旦不一致就出现「午餐 12:30 结束、下一站
13:12 到、车程写 32 分钟」这种对不上的空档（文档 §1.1 缺陷 2）。
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from app.solver.params import to_hhmm, to_min

#: 入园/找入口缓冲（分钟）：景区要排队验票、找入口；餐饮/住宿不需要。
ENTRY_BUFFER_SIGHT = 10
ENTRY_BUFFER_MEAL = 0
ENTRY_BUFFER_LODGE = 0
#: 路网合理性自检阈值（§5.2）
ANOMALY_SHORT_DIST_KM = 8.0
ANOMALY_SHORT_MINUTES = 25
ANOMALY_DETOUR_RATIO = 2.5


def entry_buffer(category: str) -> int:
    """按站点类别取入园缓冲（§5.1 参数表）。"""
    if category in ("meal", "food"):
        return ENTRY_BUFFER_MEAL
    if category in ("lodge", "lodging"):
        return ENTRY_BUFFER_LODGE
    return ENTRY_BUFFER_SIGHT


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = math.radians(lat2 - lat1), math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


@dataclass
class LegCheck:
    """路网合理性自检结果（§5.2）。"""

    anomaly: bool = False
    reason: str = ""
    detour_ratio: float = 0.0


def check_leg_sanity(*, distance_m: int, minutes: int, est_km: float | None = None) -> LegCheck:
    """路网合理性自检：命中即视为 `travel_anomaly`（文档 §5.2）。

    规则：
    1. 距离 < 8km 且 minutes > 25 —— 市区短途不该这么慢；
    2. 实际距离 / 直线距离 > 2.5 —— 绕路异常（4.3km 记 20 分钟属正常，
       但 5.6km 记 32 分钟且直线只有 1km 就异常）；
    3. 直线距离为 0 但耗时 > 0 —— 坐标缺失导致的假路径。
    """
    km = distance_m / 1000.0
    if est_km is not None and est_km > 0:
        ratio = km / est_km if est_km else 0.0
        if ratio > ANOMALY_DETOUR_RATIO:
            return LegCheck(True, "detour_ratio_exceeded", ratio)
    else:
        ratio = 0.0
    if km < ANOMALY_SHORT_DIST_KM and minutes > ANOMALY_SHORT_MINUTES:
        return LegCheck(True, "short_distance_too_slow", ratio)
    if km <= 0.05 and minutes > 5:
        return LegCheck(True, "zero_distance_but_timed", ratio)
    return LegCheck(False, "", ratio)


@dataclass
class ScheduledStop:
    """链式计算后的站点（字段对齐 §4 Stop）。"""

    poi_id: int
    name: str = ""
    category: str = "scenic"
    arrive: str = ""
    depart: str = ""
    stay_min: int = 0
    leg_minutes: int = 0
    leg_mode: str = "transit"
    leg_from_id: int | None = None
    leg_distance_m: int = 0
    leg_estimated: bool = False
    entry_buffer_min: int = 0
    anomaly: bool = False
    anomaly_reason: str = ""


@dataclass
class ScheduleResult:
    """一天的链式排程结果。"""

    stops: list[ScheduledStop] = field(default_factory=list)
    day_start: str = ""
    day_end: str = ""
    issues: list[dict[str, Any]] = field(default_factory=list)

    @property
    def overflow(self) -> bool:
        return any(i.get("ruleId") == "time_overflow" for i in self.issues)


def schedule_day(
    stops: list[dict[str, Any]],
    *,
    day_start: str,
    day_end: str,
    travel_of,
) -> ScheduleResult:
    """按链式公式给一天的 stops 赋时间（§5.1 伪码的 Python 版）。

    Args:
        stops: 已排序的站点，每项至少含 `poi_id` / `stay_minutes` / `category`，
            以及可选的 `lat`/`lng`（供路网查询）。
        day_start: 当日出发时刻 "HH:MM"（来自配置/偏好，**不来自 LLM**）。
        day_end: 当日收尾上限 "HH:MM"（min(日落-30, 用户上限)）。
        travel_of: 回调 `(from_stop, to_stop) -> (minutes, mode, distance_m, estimated)`；
            `from_stop` 为 None 表示从住宿锚点出发（当日首站）。

    Returns:
        `ScheduleResult`：填充了 arrive/depart/leg 的站点 + 越界 issue。
    """
    result = ScheduleResult(day_start=day_start, day_end=day_end)
    t = to_min(day_start)
    limit = to_min(day_end)
    prev: dict[str, Any] | None = None

    for raw in stops:
        category = str(raw.get("category") or "scenic")
        stay = int(raw.get("stay_minutes") or raw.get("stay_min") or 0)
        minutes, mode, distance_m, estimated = travel_of(prev, raw)
        buf = entry_buffer(category)
        arrive = t + int(minutes) + buf
        depart = arrive + stay

        poi_id = int(raw.get("poi_id") or 0)
        sanity = check_leg_sanity(
            distance_m=int(distance_m or 0), minutes=int(minutes or 0),
            est_km=haversine_km(
                float(raw.get("prev_lat") or raw.get("lat") or 0),
                float(raw.get("prev_lng") or raw.get("lng") or 0),
                float(raw.get("lat") or 0), float(raw.get("lng") or 0),
            ) if raw.get("lat") else None,
        )
        sched = ScheduledStop(
            poi_id=poi_id,
            name=str(raw.get("name_zh") or raw.get("name") or ""),
            category=category,
            arrive=to_hhmm(arrive),
            depart=to_hhmm(depart),
            stay_min=stay,
            leg_minutes=int(minutes or 0),
            leg_mode=str(mode or "transit"),
            leg_from_id=int(prev["poi_id"]) if prev and prev.get("poi_id") else None,
            leg_distance_m=int(distance_m or 0),
            leg_estimated=bool(estimated),
            entry_buffer_min=buf,
            anomaly=sanity.anomaly,
            anomaly_reason=sanity.reason,
        )
        result.stops.append(sched)
        if sanity.anomaly:
            result.issues.append({
                "ruleId": "travel_anomaly", "level": "hard", "target": f"poi_{poi_id}",
                "message": f"路段耗时与距离不匹配（{distance_m}m / {minutes}min，{sanity.reason}）",
                "fixHint": "recompute_leg",
            })
        t = depart
        prev = raw

    if result.stops and t > limit:
        result.issues.append({
            "ruleId": "time_overflow", "level": "hard",
            "target": f"poi_{result.stops[-1].poi_id}",
            "message": f"末站离开 {to_hhmm(t)} 超过当日上限 {day_end}",
            "fixHint": "drop_or_compress",
        })
    result.day_end = to_hhmm(t) if result.stops else day_start
    return result


def verify_chain(
    stops: list[dict[str, Any]],
    *,
    day_start: str,
    travel_of,
    tolerance_min: int = 1,
) -> list[dict[str, Any]]:
    """独立复核：把现有 plan 的到达时刻按链式公式重算，返回不一致项（§5.5）。

    这是 `time_chain_mismatch` 的实现——**不信任写入方**，自己再算一遍。
    """
    issues: list[dict[str, Any]] = []
    t = to_min(day_start)
    prev: dict[str, Any] | None = None
    for raw in stops:
        category = str(raw.get("category") or "scenic")
        stay = int(raw.get("stay_minutes") or 0)
        minutes, _mode, _dist, _est = travel_of(prev, raw)
        expected_arrive = t + int(minutes) + entry_buffer(category)
        actual = raw.get("arrive")
        if actual:
            try:
                if abs(expected_arrive - to_min(str(actual))) > tolerance_min:
                    issues.append({
                        "ruleId": "time_chain_mismatch", "level": "hard",
                        "target": f"poi_{raw.get('poi_id')}",
                        "message": f"到达时刻 {actual} 与链式计算 {to_hhmm(expected_arrive)} 不一致",
                        "fixHint": "recompute_chain",
                    })
            except (ValueError, TypeError):
                issues.append({
                    "ruleId": "time_chain_mismatch", "level": "hard",
                    "target": f"poi_{raw.get('poi_id')}",
                    "message": f"到达时刻 {actual!r} 不是合法 HH:MM",
                    "fixHint": "recompute_chain",
                })
        depart = raw.get("leave") or raw.get("depart")
        if depart:
            try:
                t = to_min(str(depart))
            except (ValueError, TypeError):
                t = expected_arrive + stay
        else:
            t = expected_arrive + stay
        prev = raw
    return issues


#: 合成站点的哨兵 poi_id：-1 = 午餐，-2 = 晚餐（见 solver/model.py:384）。
#: 这类站点没有真实 POI，`travel.from` 写 `"meal"`，且**不参与链路锚点**。
_SYNTHETIC_POI_IDS = frozenset({-1, -2})

#: 允许的 `travel.from` 非 POI 取值：`origin`（当日首站）、`meal`（合成餐点）。
_NON_POI_FROM = frozenset({"origin", "meal"})


def verify_leg_from(stops: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """复核 `leg.fromId` 是否等于上一站（首站除外，§4.1 不变量 2 / §5.5）。

    合成站点（meal，哨兵 id -1/-2）的特殊约定
    ------------------------------------------
    排程器为「午餐/晚餐」生成的是**合成站点**：没有真实 POI，`travel.from` 写
    `"meal"`，且 meal 之后的站点 `from` 直接指向上一个**真实** POI（跳过 meal）。

    旧实现把 meal 站当成普通站点参与链路校验，产生两条必然误报：

        poi=150 from=poi_720
        poi=-2  from=meal        ← 误报「起点 meal 不是上一站 poi_150」
        poi=105 from=poi_150     ← 误报「起点 poi_150 不是上一站 poi_-2」

    实测 116 条历史行程里 meal 段全部命中这两条（交付包发现 #8）。
    修复：合成站点不更新 `prev_id`，也不对它做 from 校验；它之后的站点
    仍以「上一个真实 POI」为锚点。
    """
    issues: list[dict[str, Any]] = []
    prev_id: int | None = None
    for idx, raw in enumerate(stops):
        poi_id = raw.get("poi_id")
        is_synthetic = poi_id in _SYNTHETIC_POI_IDS or poi_id is None
        travel = raw.get("travel") or {}
        from_ref = travel.get("from")

        # 合成站点：不校验、不更新锚点（它没有真实 POI 身份）
        if is_synthetic:
            continue

        if idx > 0 and prev_id is not None:
            expected = f"poi_{prev_id}"
            if from_ref and from_ref not in (expected, *_NON_POI_FROM):
                issues.append({
                    "ruleId": "leg_from_mismatch", "level": "hard",
                    "target": f"poi_{poi_id}",
                    "message": f"路段起点 {from_ref} 不是上一站 {expected}",
                    "fixHint": "recompute_chain",
                })
        prev_id = poi_id
    return issues
