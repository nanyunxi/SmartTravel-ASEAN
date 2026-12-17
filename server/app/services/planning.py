"""确定性规划服务（重构提示词 §4.2 / Stage 1）。

把原先纠缠在 `fsm.py` 里的"求解 + 校验 + 修复循环"抽成**无状态纯函数**：
输入 `PlanningBrief`，输出 `PlanResult` / `ValidationResult` / `PlanOutcome`。

铁律靠架构隔离，不靠代码纪律：
- 求解与校验**永不经过 LLM**：本模块只调用既有 `solver/model.py` 与 `services/itinerary.py`，
  不重写算法；
- `validate()` **独立重算**：从 facts/Brief 重新计算，不读求解器中间结果、不复用缓存；
- 校验不通过按**有限次修复（上限 3 轮）**，仍失败明确告知用户，不静默交付；
- 本模块不读写会话状态、不依赖 `fsm`，可被并发调用。
"""
from __future__ import annotations

import functools
import logging
from dataclasses import dataclass, field
from typing import Any

from app.core.errors import ApiError
from app.schemas.brief import PlanningBrief
from app.services import itinerary as svc

logger = logging.getLogger("zhiyou.planning")

#: 校验不通过时的最大修复轮数（红线 3）。
MAX_REPAIR_ROUNDS = 3


# ---------------- 事实包 ----------------

@dataclass
class FactBundle:
    """规划/校验共用的只读事实包。

    由 DB 预加载（`from_db`）或测试注入；`validate` 用它做**独立重算**，
    避免与求解器共享任何中间结果。
    """

    candidates: list[Any] = field(default_factory=list)
    fact_index: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_db(cls, db: Any, slots: Any) -> "FactBundle":
        """从 DB 预加载候选站点（校验用的窗口/出处按需再取）。"""
        try:
            candidates = svc.current_candidates(db, slots)
        except Exception:  # 预加载失败不阻断，validate 会按需回退到 DB
            candidates = []
        return cls(candidates=list(candidates or []))


# ---------------- 结果结构 ----------------

@dataclass
class PlanResult:
    """一次求解的产出（不含会话状态）。"""

    plan: dict = field(default_factory=dict)
    status: str = "failed"
    locale: str = "vi-VN"
    itinerary_id: int | None = None
    conflict_options: list[dict] = field(default_factory=list)
    warnings: list[dict] = field(default_factory=list)
    solver_stats: dict = field(default_factory=dict)
    relax_budget: bool = False
    relax_walk: bool = False

    @property
    def feasible(self) -> bool:
        return bool(self.plan.get("days"))


@dataclass
class ValidationResult:
    """独立重算的校验结果。"""

    ok: bool
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    report: dict = field(default_factory=dict)


@dataclass
class PlanOutcome:
    """`plan()` 的组合结果：求解 + 校验 + 有限次修复。"""

    ok: bool
    plan: PlanResult | None = None
    validation: ValidationResult | None = None
    message: str = ""
    #: 供 SSE `warning` 事件回放的修复轨迹。
    trace: list[dict] = field(default_factory=list)

    @property
    def conflict_options(self) -> list[dict]:
        return list((self.plan.conflict_options if self.plan else []) or [])


# ---------------- 求解 / 校验 ----------------

def _owner_for(brief: PlanningBrief) -> dict[str, Any]:
    """规划服务无状态：不绑定会话属主，落库由调用方（dispatcher）负责。"""
    return {"user_id": None, "guest_id": None}


def solve(
    brief: PlanningBrief,
    *,
    db: Any,
    facts: FactBundle | None = None,
    relax_budget: bool = False,
    relax_walk: bool = False,
) -> PlanResult:
    """求解：复用既有 `generate_itinerary`（内部复用 solver，不重写算法）。

    ``persist=False``：规划服务不落库，落库由编排层在确定阶段完成（无状态、可并发）。
    无解时返回带 `conflict_options` 的 `PlanResult`（不抛异常，交由上层转 `conflict` 事件）。
    """
    if brief.slots.origin is None:
        raise ApiError("VALIDATION_ERROR", "请先选择出发地（origin 无默认值）")

    itinerary, detail = svc.generate_itinerary(
        db,
        brief.slots,
        brief.language,
        owner=_owner_for(brief),
        persist=False,
        relax_budget=relax_budget,
        relax_walk=relax_walk,
    )
    plan = (detail or {}).get("plan") or {}
    return PlanResult(
        plan=plan,
        status=(detail or {}).get("status", "failed"),
        locale=brief.language,
        itinerary_id=(itinerary.id if itinerary is not None else None),
        conflict_options=list((detail or {}).get("conflict_options") or []),
        warnings=list((detail or {}).get("warnings") or []),
        solver_stats=dict((detail or {}).get("solver_stats") or {}),
        relax_budget=relax_budget,
        relax_walk=relax_walk,
    )


def validate(
    brief: PlanningBrief,
    plan: PlanResult,
    *,
    db: Any,
    facts: FactBundle | None = None,
) -> ValidationResult:
    """独立重算校验（红线 3）：从 facts/Brief 重新计算，不复用求解器中间结果。"""
    bundle = facts or FactBundle.from_db(db, brief.slots)
    report = svc.run_validate(
        plan.plan,
        brief.slots,
        db,
        candidates=bundle.candidates or None,
        fact_index=bundle.fact_index or None,
    )
    errors = list(report.get("errors") or [])
    warnings = list(report.get("warnings") or [])
    return ValidationResult(ok=not errors, errors=errors, warnings=warnings, report=report)


async def plan(
    brief: PlanningBrief,
    *,
    db: Any,
    facts: FactBundle | None = None,
    max_repairs: int = MAX_REPAIR_ROUNDS,
) -> PlanOutcome:
    """组合：solve → validate → 有限次修复（上限 `max_repairs`）。

    - 第一轮严格求解；若校验不通过，逐轮放宽预算/体力重解，最多 `max_repairs` 轮；
    - 仍失败：`ok=False`，`message` 明确告知用户，**不静默交付**；
    - 无解（feasible=False）：返回冲突方案供 SSE `conflict` 事件回放。
    """
    import anyio

    bundle = facts or FactBundle.from_db(db, brief.slots)
    trace: list[dict] = []

    def _do_solve(relax: bool) -> PlanResult:
        return solve(brief, db=db, facts=bundle, relax_budget=relax, relax_walk=relax)

    # 第 0 轮：严格求解。
    result = await anyio.to_thread.run_sync(functools.partial(_do_solve, False))
    trace.append({"round": 0, "relax": False, "feasible": result.feasible,
                  "status": result.status})

    if not result.feasible:
        return PlanOutcome(
            ok=False, plan=result,
            validation=ValidationResult(ok=False, report={}),
            message="当前需求暂时排不出可行行程，请调整天数、预算或景点。",
            trace=trace,
        )

    validation = validate(brief, result, db=db, facts=bundle)
    trace.append({"round": 0, "validate_ok": validation.ok, "errors": validation.errors})

    rounds = 0
    while not validation.ok and rounds < max_repairs:
        rounds += 1
        result = await anyio.to_thread.run_sync(functools.partial(_do_solve, True))
        trace.append({"round": rounds, "relax": True, "feasible": result.feasible,
                      "status": result.status})
        if not result.feasible:
            break
        validation = validate(brief, result, db=db, facts=bundle)
        trace.append({"round": rounds, "validate_ok": validation.ok, "errors": validation.errors})

    if validation.ok:
        return PlanOutcome(ok=True, plan=result, validation=validation,
                           message="行程已生成并通过校验。", trace=trace)

    return PlanOutcome(
        ok=False, plan=result, validation=validation,
        message="行程已生成，但校验未完全通过，部分时段为估算值，请留意提示。",
        trace=trace,
    )


def persist_result(
    brief: PlanningBrief,
    result: PlanResult,
    *,
    db: Any,
    owner: dict[str, Any],
    conversation_id: int | None = None,
    title: str | None = None,
    validation: ValidationResult | None = None,
) -> int | None:
    """把无状态求解结果落库为一条 `Itinerary`，返回其 id（编排层职责，非规划服务职责）。

    规划服务本身不落库；只有编排层确认要交付给用户时才调用本函数，
    保证"求解可并发、落库只在一处"。
    """
    from app.models import Itinerary

    plan = result.plan or {}
    try:
        itinerary = Itinerary(
            user_id=owner.get("user_id"),
            guest_id=owner.get("guest_id"),
            conversation_id=conversation_id,
            locale=brief.language,
            title=title or svc.default_title(brief.slots),
            request_json=brief.slots.model_dump(),
            plan_json=plan,
            status=result.status,
            solver_stats=result.solver_stats,
            validator_report=(validation.report if validation is not None else {}) or {},
            facts_snapshot=svc.fact_ids_of(plan),
            share_token=None,
            version=1,
        )
    except Exception as exc:  # 落库失败不阻断响应，仅记录
        logger.warning("plan_persist_failed", extra={"extra_fields": {"err": str(exc)}})
        return None
    db.add(itinerary)
    db.flush()
    return getattr(itinerary, "id", None)
