"""行程接口：查询 / 局部重排（C2 契约，§7.5 / §8.6）。

- POST /itineraries/{id}/replan 必带 Idempotency-Key，同 key 10 分钟内返回同一结果。
- 结构变更（add/remove/swap）遇 locked_day=True 返回业务错误 LOCKED_DAY_CONFLICT；
  错误以固定信封返回（errors.* 由前端 i18n 按 code 提示）。
- 状态变更（lock_day/unlock_day/lock/unlock）就地改 plan_json，不重排。
- facts_snapshot 在重排中保持不变（§8.6 一致性要求）。
"""
from __future__ import annotations

import copy
import time
from typing import Any

from fastapi import APIRouter, Depends, Header
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.db import get_db
from app.core.errors import ApiError
from app.models import Itinerary, User
from app.solver.replan import apply_lock_change, check_locked_day, replan_diff

router = APIRouter(prefix="/itineraries", tags=["itinerary"])

IDEMPOTENCY_TTL = 600  # 10 分钟，与 web/src/api/client.ts 一致

# 幂等缓存：生产应落 Redis/DB，这里进程内实现，语义与 TTL 一致
_idempotency: dict[str, tuple[float, dict[str, Any]]] = {}


class ReplanChangeIn(BaseModel):
    type: str
    poi_id: int | None = None
    day_index: int | None = None
    replacement_poi_id: int | None = None


class ReplanIn(BaseModel):
    change: ReplanChangeIn
    frozen: dict[str, Any] | None = None


def _load_owned(db: Session, itinerary_id: int, user: User) -> Itinerary:
    it = db.get(Itinerary, itinerary_id)
    if it is None or it.user_id != user.id:
        raise ApiError("AUTH_FORBIDDEN", "无权访问该行程")
    return it


def _code(value_error: ValueError) -> str:
    return str(value_error)


@router.post("/{itinerary_id}/replan")
def replan(
    itinerary_id: int,
    body: ReplanIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> dict[str, Any]:
    if not idempotency_key:
        raise ApiError("VALIDATION_ERROR", "缺少 Idempotency-Key")

    # 归属校验先于幂等查询：避免猜中 key 就能读到他人结果；key 按用户隔离
    it = _load_owned(db, itinerary_id, user)
    scoped_key = f"{user.id}:{idempotency_key}"
    hit = _idempotency.get(scoped_key)
    if hit and time.time() - hit[0] < IDEMPOTENCY_TTL:
        return copy.deepcopy(hit[1])

    original = copy.deepcopy(it.plan_json)
    before = copy.deepcopy(it.plan_json)
    change = body.change.model_dump(exclude_none=True)
    day_index = int(change.get("day_index") or 1)

    try:
        # 天级锁定守卫优先于结构变更；状态变更始终允许
        check_locked_day(before, change["type"], day_index)
        note_key = apply_lock_change(before, change) if change["type"] in {
            "lock_day", "unlock_day", "lock", "unlock"
        } else None
        # per-point 锁定同步维护 request_json.must_visit，与前端 mock 语义一致
        if change["type"] in {"lock", "unlock"}:
            slots = it.request_json
            must_visit = list(slots.get("must_visit") or [])
            poi_id = change.get("poi_id")
            if change["type"] == "lock" and poi_id not in must_visit:
                must_visit.append(poi_id)
            elif change["type"] == "unlock":
                must_visit = [x for x in must_visit if x != poi_id]
            slots["must_visit"] = must_visit
            it.request_json = slots
    except ValueError as exc:
        raise ApiError(_code(exc), _code(exc), {"business": True}) from exc

    # 结构变更尚未接真机求解器：本阶段明确返回未实现，不伪造重排结果。
    if note_key is None:
        raise ApiError("INTERNAL", "结构变更重排尚未接入求解器")

    it.plan_json = before
    it.version += 1
    db.flush()
    result = {
        "itinerary_id": it.id,
        "version": it.version,
        # 状态变更不改站点顺序，diff 为 0；保留结构供前端统一处理
        "diff": replan_diff(before=original, after=before),
        "note_key": note_key,
        "plan": it.plan_json,
    }
    _idempotency[scoped_key] = (time.time(), copy.deepcopy(result))
    return result


@router.get("/{itinerary_id}")
def get_itinerary(
    itinerary_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    it = _load_owned(db, itinerary_id, user)
    return {
        "id": it.id,
        "version": it.version,
        "status": it.status,
        "request_json": it.request_json,
        "plan_json": it.plan_json,
    }
