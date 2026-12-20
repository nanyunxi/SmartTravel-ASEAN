"""对外序列化：把 ORM 对象 / plan 转成 API 响应结构。

- `to_detail`：行程详情（含 `plan`、`request`、校验报告、冲突方案）
- `status_from_report`：校验报告 → 行程状态（validated / reference_based / failed）
"""



from __future__ import annotations

from app.models import Itinerary


def status_from_report(report: dict) -> str:
    """校验报告 → 行程状态。

    `stop_count`（校验器新增）= 0 时一律 `failed`：没有任何站点就不存在"时段"，
    此前各项检查零次执行会真空通过，0 站行程因此被标成 `validated`（信任层假阳性）。
    缺 `stop_count` 的老报告按原口径处理（不猜），避免历史数据被误判。
    """
    if report.get("errors"):
        return "failed"
    if report.get("stop_count") == 0:
        return "failed"
    if report.get("unverified_segments"):
        return "unverified"
    if report.get("reference_based_stops"):
        return "reference_based"
    return "validated"



def to_detail(itinerary: Itinerary, conflict_options: list[dict] | None = None) -> dict:
    """行程详情序列化。

    **注意**：这里**不要**导入 `conflict.conflict_options`——
    参数名与之同名，延迟导入会遮蔽参数，导致返回值里塞进函数对象
    （实测 `PydanticSerializationError: Unable to serialize unknown type: function`）。
    `conflict_options` 由调用方传入，本函数只做透传。
    """
    stats = itinerary.solver_stats or {}
    report = itinerary.validator_report or {}
    return {
        "itinerary_id": itinerary.id,
        "version": itinerary.version,
        "status": itinerary.status,
        "locale": itinerary.locale,
        "solver_stats": {
            "feasible": bool(stats.get("feasible", False)),
            "optimal": bool(stats.get("optimal", False)),
            "solve_ms": int(stats.get("solve_ms", 0)),
            "dropped": [str(x) for x in (stats.get("dropped") or [])],
            "relaxations": list(stats.get("relaxations") or []),
        },
        "validator_report": report,
        "plan": itinerary.plan_json,
        # `request_json`：生成这份行程时的原始请求槽位（含 `must_visit` 锁定列表）。
        # 2026-12-20 补：此前不返回，前端拿不到"锁了哪些点"，也无法在刷新后
        # 恢复锁定状态——而锁定本来就是跨请求持久化的能力。
        "request": itinerary.request_json or {},
        "conflict_options": conflict_options or [],
        "warnings": report.get("warnings", []),
    }

