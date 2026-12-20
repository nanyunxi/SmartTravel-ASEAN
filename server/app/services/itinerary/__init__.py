"""行程服务（原 `services/itinerary.py` 单文件，2026-12-20 按职责拆分）。

模块地图
--------
| 子模块 | 职责 | 主要入口 |
|---|---|---|
| `build` | 生成链路：候选→payload→求解→校验→行程 | `generate_itinerary` |
| `replan` | 结构变更局部重排 | `replan_structural` |
| `conflict` | 跨城日 / 不可行 / 插入建议 | `cross_city_options` |
| `present` | 对外序列化 | `to_detail` |

**兼容性**：本文件 re-export 全部公共名，`from app.services.itinerary import X`
与 `svc.X(...)` 全部照旧可用——拆分对调用方无感。
"""
from __future__ import annotations

# ---- 供测试 patch 的名字 ----
# 原单文件时代这些就在 `app.services.itinerary` 的模块命名空间里，
# 测试用 `monkeypatch.setattr(svc, "get_settings", ...)` 打桩。
# 拆分后必须继续在包级别可见，否则 patch 静默失效（AttributeError 或打错对象）。
from app.core.config import get_settings  # noqa: F401
from app.core.errors import ApiError  # noqa: F401
from app.services.itinerary.build import (  # noqa: F401
    _ADVANCE_BOOKING_RE,
    DEFAULT_STAY_BY_INTENSITY,
    _candidates_for_ids,
    _city_centers_payload,
    _coords_of,
    _needs_advance_booking,
    _origin_city,
    _poi_block_reason,
    _solve_direct,
    _solve_variant,
    _stop_latlng,
    _to_hhmm_safe,
    _to_min_safe,
    _today_iso,
    _trim_for_matrix,
    _warnings_for_stop,
    build_matrix,
    build_payload,
    current_candidates,
    default_title,
    drop_unfilled_days,
    enrich_plan,
    fact_ids_of,
    generate_itinerary,
    logger,
    rail_minutes_map,
    refine_legs_with_real_network,
    run_validate,
    solve_payload,
    stay_minutes_of,
)
from app.services.itinerary.conflict import (  # noqa: F401
    CROSS_CITY_MIN_KM,
    CROSS_CITY_MIN_MINUTES,
    _heuristic_placement,
    conflict_options,
    cross_city_options,
    suggest_placements,
)
from app.services.itinerary.present import status_from_report, to_detail  # noqa: F401
from app.services.itinerary.replan import (  # noqa: F401
    SLOT_WINDOWS,
    _apply_slot_window,
    _day_poi_ids,
    _deepcopy_plan,
    _plan_day_summary,
    _solve_one_day_with_add,
    clear_candidate_cache,
    replan_structural,
)

# 求解池入口：测试用 `monkeypatch.setattr(svc, "solve_queued", ...)` 打桩，
# 所以必须在包级别可见（原单文件时代它在模块命名空间里）。
from app.solver.pool import SolveBusy, solve_queued  # noqa: F401
