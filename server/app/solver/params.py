"""求解器参数表（§8.7）。默认值来自设计文档；【待填】项上线前由负责人标定。"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class SolverParams:
    day_start: str = "08:00"
    day_end: str = "21:00"
    # relaxed / intensive 每日 POI 上限与步行上限（分钟）
    poi_cap: dict[str, int] = field(default_factory=lambda: {"relaxed": 5, "intensive": 8})
    walk_cap: dict[str, int] = field(default_factory=lambda: {"relaxed": 120, "intensive": 240})
    # 老人体力折减系数、末班缓冲
    elder_factor: float = 0.6
    last_bus_buffer_min: int = 20
    # 求解硬超时（秒）
    solve_timeout_s: int = 3
    # 用餐触发窗口
    meal_windows: tuple[tuple[str, str], ...] = (("11:30", "13:30"), ("17:30", "19:30"))
    # 【可执行性】午/晚餐至少留出的时长（分钟）。没有可用餐饮点位时，
    # 计划里也要显式留出这段时间（"午餐（自行安排）"），而不是让景点把它吃掉。
    meal_minutes: dict[str, int] = field(default_factory=lambda: {"lunch": 60, "dinner": 60})
    # 【可执行性】景点之间每段的交通缓冲（分钟）：找车位/等车/排队/找入口。
    # 纯路网时长是"车在动"的时间，现实里到站后还要花时间，不留缓冲的行程一定误点。
    leg_buffer_min: int = 10
    # 重排稳定性阈值（≤4 站短行程以本指标替代 30% 口径，§7.5）
    replan_stability_min: float = 0.95
    # 估算：直线距离 × 系数换算步行分钟（无高德 key 时的降级，provider=estimate）
    estimate_detour_factor: float = 1.4
    walk_speed_m_per_min: float = 70.0
    transit_speed_m_per_min: float = 300.0
    # 高峰分桶（§6.3）：transit 按 peak/offpeak 两档
    peak_hours: tuple[str, str] = ("07:00", "09:30")


PARAMS = SolverParams()


def to_min(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def to_hhmm(minutes: int) -> str:
    return f"{minutes // 60:02d}:{minutes % 60:02d}"
