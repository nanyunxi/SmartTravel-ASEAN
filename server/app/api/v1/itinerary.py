"""行程接口：生成 / 查询 / 局部重排 / 锁定 / 认领 / 快照 / 导出 / 对照卡（§7.3 / §7.5 / §8.6）。

- POST /itineraries 由确认槽位生成行程（用户）。
- POST /itineraries/anonymous 免登录生成"两天一晚"（游客令牌，受匿名护栏限制）。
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

from fastapi import APIRouter, Depends, Header, Request
from fastapi.responses import PlainTextResponse
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_guest_id, get_owner, guest_id_from_header
from app.core import kv
from app.core.db import get_db
from app.core.errors import ApiError
from app.core.net import client_ip
from app.core.quota import check_anon_quota
from app.models import Itinerary, ItineraryDay, ItineraryLock, User
from app.schemas.admin import LockIn
from app.schemas.itinerary import ItineraryCreate, ReplanIn, SuggestPlacementIn
from app.services import itinerary as svc

router = APIRouter(prefix="/itineraries", tags=["itinerary"])

IDEMPOTENCY_TTL = 600  # 10 分钟，与 web/src/api/client.ts 一致

# 幂等缓存：键 idem:{user_id}:{key}，落 Redis（SET NX EX 600）；Redis 不可用时由
# core/kv.py 降级为进程内存储。降级路径加"每进程最多 1000 条、超出淘汰最旧"上限，
# 防止客户端用随机 Idempotency-Key 无界撑大内存。
_IDEM_MAX_LOCAL = 1000
_IDEM_TS_KEY = "idem:_local_ts"


def _idem_key(user_id: int, key: str) -> str:
    return f"idem:{user_id}:{key}"


def _idem_get(user_id: int, key: str) -> dict[str, Any] | None:
    hit = kv.get(_idem_key(user_id, key))
    return hit if isinstance(hit, dict) else None


def _idem_put(user_id: int, key: str, value: dict[str, Any]) -> None:
    # nx=True：并发同 key 只保留第一个结果（其余请求仍各自算完，但缓存不被覆盖）
    full_key = _idem_key(user_id, key)
    written = kv.set_ex(full_key, value, IDEMPOTENCY_TTL, nx=True)
    # 降级路径需要自己维护淘汰用的时间戳索引（Redis 有 TTL，不需要）。
    # 只在真正写入时登记，否则 stamps 永远为空、淘汰逻辑空转。
    if written:
        _record_local_idem(full_key)
    _trim_local_idem()


def _record_local_idem(full_key: str) -> None:
    """把新写入的幂等键登记进淘汰索引（仅进程内降级路径需要）。"""
    if kv.available():
        return
    stamps = kv.get(_IDEM_TS_KEY)
    if not isinstance(stamps, dict):
        stamps = {}
    stamps[full_key] = time.time()
    kv.set_ex(_IDEM_TS_KEY, stamps, IDEMPOTENCY_TTL)


def _trim_local_idem() -> None:
    """降级路径的内存上限保护（Redis 有 TTL 自动过期，进程内 dict 没有）。"""
    if kv.available():
        return
    stamps = kv.get(_IDEM_TS_KEY)
    if not isinstance(stamps, dict):
        stamps = {}
    if len(stamps) <= _IDEM_MAX_LOCAL:
        return
    # 淘汰最旧的一批（按写入时间）
    oldest = sorted(stamps.items(), key=lambda kv_item: kv_item[1])[: len(stamps) - _IDEM_MAX_LOCAL]
    for k, _ts in oldest:
        kv.delete(k)
        stamps.pop(k, None)
    kv.set_ex(_IDEM_TS_KEY, stamps, IDEMPOTENCY_TTL)


# ---------------- 内部工具 ----------------

def _load_owned(db: Session, itinerary_id: int, user: User) -> Itinerary:
    it = db.get(Itinerary, itinerary_id)
    if it is None or it.user_id != user.id:
        raise ApiError("AUTH_FORBIDDEN", "无权访问该行程")
    return it


def _code(value_error: ValueError) -> str:
    return str(value_error)


# ---------------- 生成 ----------------

@router.post("")
def create_itinerary(
    body: ItineraryCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """由确认后的槽位生成行程（§7.3）。"""
    slots = body.request
    locale = body.locale or slots.locale
    it, detail = svc.generate_itinerary(
        db, slots, locale,
        owner={"user_id": user.id, "guest_id": None},
        conversation_id=body.conversation_id,
    )
    return detail


@router.post("/anonymous")
def create_anonymous(
    body: ItineraryCreate,
    request: Request,
    db: Session = Depends(get_db),
    guest_id: str = Depends(get_guest_id),
) -> dict[str, Any]:
    """免登录生成"两天一晚"：days 由服务端强制为 2，忽略请求里的其他天数（§5.4 / §13）。"""
    slots = body.request.model_copy(update={"days": 2})
    check_anon_quota(guest_id, client_ip(request))
    locale = body.locale or slots.locale
    it, detail = svc.generate_itinerary(
        db, slots, locale,
        owner={"user_id": None, "guest_id": guest_id},
        conversation_id=body.conversation_id,
    )
    return detail


# ---------------- 查询 / 认领 ----------------

@router.get("")
def list_itineraries(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[dict[str, Any]]:
    rows = db.query(Itinerary).filter(Itinerary.user_id == user.id).order_by(Itinerary.id.desc()).limit(50).all()
    return [svc.to_detail(r) for r in rows]


@router.post("/{itinerary_id}/claim")
def claim_itinerary(
    itinerary_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    guest_id: str | None = Depends(guest_id_from_header),
) -> dict[str, Any]:
    """登录后认领匿名行程：user_id 落到当前账号，guest_id 置空，plan_json 与 version 不变。"""
    it = db.get(Itinerary, itinerary_id)
    if it is None:
        raise ApiError("NOT_FOUND", "行程不存在")
    if it.user_id is not None:
        if it.user_id != user.id:
            raise ApiError("AUTH_FORBIDDEN", "无权认领该行程")
        return svc.to_detail(it)
    if guest_id is None or it.guest_id != guest_id:
        raise ApiError("AUTH_FORBIDDEN", "只能认领本设备的匿名行程")
    it.user_id = user.id
    it.guest_id = None
    db.flush()
    return svc.to_detail(it)


@router.get("/{itinerary_id}")
def get_itinerary(
    itinerary_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    it = _load_owned(db, itinerary_id, user)
    return svc.to_detail(it)


@router.delete("/{itinerary_id}")
def delete_itinerary(
    itinerary_id: int,
    db: Session = Depends(get_db),
    owner: dict = Depends(get_owner),
) -> dict[str, Any]:
    """删除已有行程（登录用户按 user_id、游客按本设备 guest_id，均仅本人可删）。

    - 子表 itinerary_days / itinerary_locks 随行清理（显式删，不依赖数据库级联行为）；
    - share_token 随行删除 → 旧分享链接立即 404（GET /share/{token}）。
    - 不存在返回 NOT_FOUND；非本人返回 AUTH_FORBIDDEN（不透露他人行程是否存在）。
    """
    it = db.get(Itinerary, itinerary_id)
    if it is None:
        raise ApiError("NOT_FOUND", "行程不存在")
    uid = owner.get("user_id")
    gid = owner.get("guest_id")
    mine = (uid is not None and it.user_id == uid) or (
        it.user_id is None and gid is not None and it.guest_id == gid
    )
    if not mine:
        raise ApiError("AUTH_FORBIDDEN", "无权删除该行程")
    db.query(ItineraryDay).filter(
        ItineraryDay.itinerary_id == itinerary_id
    ).delete(synchronize_session=False)
    db.query(ItineraryLock).filter(
        ItineraryLock.itinerary_id == itinerary_id
    ).delete(synchronize_session=False)
    db.delete(it)
    db.flush()
    return {"deleted": True, "itinerary_id": itinerary_id}


# ---------------- 局部重排 ----------------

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
    hit = _idem_get(user.id, idempotency_key)
    if hit is not None:
        return copy.deepcopy(hit)

    original = copy.deepcopy(it.plan_json)
    before = copy.deepcopy(it.plan_json)
    change = body.change.model_dump(exclude_none=True)
    day_index = int(change.get("day_index") or 1)

    try:
        from app.solver.replan import apply_lock_change, check_locked_day

        # 天级锁定守卫优先于结构变更；状态变更始终允许
        check_locked_day(before, change["type"], day_index)
        note_key = apply_lock_change(before, change) if change["type"] in {
            "lock_day", "unlock_day", "lock", "unlock"
        } else None
        # per-point 锁定同步维护 request_json.must_visit，与前端 mock 语义一致
        if change["type"] in {"lock", "unlock"}:
            # 必须复制：`request_json` 是 JSONB，原地修改不会被 SQLAlchemy 追踪
            # （不生成 UPDATE，锁定操作实际不生效）。
            slots = dict(it.request_json or {})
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

    # 结构变更接真机求解器：仅解受影响天，冻结天不动
    if note_key is None:
        result = svc.replan_structural(db, it, change, day_index)
        if "error" in result:
            details: dict[str, Any] = {"business": True}
            if result.get("errors"):
                # 校验失败的具体原因（WINDOW_VIOLATION 等）：前端可逐条展示为什么不行
                details["errors"] = result["errors"]
            raise ApiError(result["error"], result["error"], details)
        before = result["before"]
        it.plan_json = result["plan"]
        it.version += 1
        it.validator_report = result["report"]
        it.status = svc.status_from_report(result["report"])
    else:
        it.plan_json = before
        it.version += 1

    db.flush()
    result = {
        "itinerary_id": it.id,
        "version": it.version,
        # 状态变更不改站点顺序，diff 为 0；保留结构供前端统一处理
        "diff": _replan_diff(original, it.plan_json),
        "note_key": note_key,
        "plan": it.plan_json,
        "solver_stats": it.solver_stats,
        "validator_report": it.validator_report,
    }
    _idem_put(user.id, idempotency_key, copy.deepcopy(result))
    return result


def _replan_diff(before: dict, after: dict) -> dict:
    from app.solver.replan import replan_diff

    return replan_diff(before=before, after=after)


# ---------------- 途经点放置建议 ----------------

@router.post("/{itinerary_id}/suggest-placement")
async def suggest_placement(
    itinerary_id: int,
    body: SuggestPlacementIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """AI 推荐「加到哪一天 + 上午/中午/晚上」。LLM 失败走规则兜底，永远返回可执行建议。"""
    it = _load_owned(db, itinerary_id, user)
    poi_ids = sorted({int(x) for x in body.poi_ids if int(x) > 0})
    if not poi_ids:
        return {"placements": [], "source": "heuristic"}
    return await svc.suggest_placements(db, it, poi_ids)


# ---------------- 锁定 ----------------

@router.post("/{itinerary_id}/locks")
def lock_poi(
    itinerary_id: int,
    body: LockIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    it = _load_owned(db, itinerary_id, user)
    # poi_id/day_index 的类型与范围已由 LockIn 保证
    poi_id = body.poi_id
    day_index = body.day_index
    change: dict[str, Any] = {"type": "lock", "poi_id": poi_id, "day_index": day_index}
    from app.solver.replan import apply_lock_change, check_locked_day

    try:
        # FIX-20：直接用字面量而非 change["type"]。change 是 dict[str, Any]，
        # 取出来的值类型被擦成 object，与 check_locked_day 的 str 形参不符。
        check_locked_day(it.plan_json, "lock", day_index)
        apply_lock_change(it.plan_json, change)
    except ValueError as exc:
        raise ApiError(_code(exc), _code(exc), {"business": True}) from exc
    # 必须复制：`request_json` 是 JSONB，原地修改不会被 SQLAlchemy 追踪
    # （不生成 UPDATE，锁定操作实际不生效）。
    slots = dict(it.request_json or {})
    must_visit = list(slots.get("must_visit") or [])
    if poi_id not in must_visit:
        must_visit.append(poi_id)
    slots["must_visit"] = must_visit
    it.request_json = slots
    it.version += 1
    db.flush()
    return {"itinerary_id": it.id, "version": it.version, "plan": it.plan_json, "note_key": "lock"}


@router.delete("/{itinerary_id}/locks/{poi_id}")
def unlock_poi(
    itinerary_id: int,
    poi_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    it = _load_owned(db, itinerary_id, user)
    day_index = 1
    change = {"type": "unlock", "poi_id": poi_id, "day_index": day_index}
    from app.solver.replan import apply_lock_change

    try:
        apply_lock_change(it.plan_json, change)
    except ValueError as exc:
        raise ApiError(_code(exc), _code(exc), {"business": True}) from exc
    # 必须复制：`request_json` 是 JSONB，原地修改不会被 SQLAlchemy 追踪
    # （不生成 UPDATE，锁定操作实际不生效）。
    slots = dict(it.request_json or {})
    must_visit = [x for x in (slots.get("must_visit") or []) if x != poi_id]
    slots["must_visit"] = must_visit
    it.request_json = slots
    it.version += 1
    db.flush()
    return {"itinerary_id": it.id, "version": it.version, "plan": it.plan_json, "note_key": "unlock"}


# ---------------- 离线快照 / 导出 / 对照卡 ----------------

def build_local_card(plan: dict) -> list[dict]:
    cards: list[dict] = []
    for day in plan.get("days", []):
        origin = day.get("origin") or {}
        for stop in day.get("stops", []):
            travel = stop.get("travel") or {}
            cards.append({
                "seq": stop.get("seq"),
                "name_zh": stop.get("name_zh", ""),
                "address_zh": stop.get("address_zh") or "【待补中文地址】",
                "arrive": stop.get("arrive", ""),
                "ticket_cny": float(stop.get("ticket_cny") or 0),
                "from_zh": travel.get("from_zh") or origin.get("address") or "",
                "to_zh": travel.get("to_zh") or stop.get("name_zh", ""),
                "travel_mode": travel.get("mode", "walking"),
                "travel_minutes": int(travel.get("minutes") or 0),
            })
    return cards


def build_export_text(plan: dict, locale: str, slots: dict) -> str:
    lines: list[str] = []
    for day in plan.get("days", []):
        lines.append(f"## Day {day.get('day_index')} · {day.get('date')} ({day.get('start_time')}–{day.get('end_time')})")
        for stop in day.get("stops", []):
            name = stop.get("name_zh")
            lines.append(f"- {stop.get('arrive')}–{stop.get('leave')} {name}")
            travel = stop.get("travel") or {}
            if travel:
                est = " [estimate]" if travel.get("estimated") else ""
                lines.append(f"  {travel.get('mode')} {travel.get('minutes')} min{est} from {travel.get('from_zh')}")
            if stop.get("ticket_known"):
                lines.append(f"  ticket ¥{stop.get('ticket_cny')}")
            for cit in stop.get("citations", []):
                lines.append(f"  [source] {cit.get('source_title')} ({cit.get('fetched_at')}): {cit.get('original_text')}")
        lines.append("")
    return "\n".join(lines)


@router.post("/{itinerary_id}/offline-snapshot")
def offline_snapshot(
    itinerary_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    it = _load_owned(db, itinerary_id, user)
    return {
        "itinerary_id": it.id,
        "version": it.version,
        "locale": it.locale,
        "generated_at": _now_iso(),
        "plan": it.plan_json,
        "messages_i18n": _snapshot_i18n(it.plan_json, it.locale),
    }


@router.get("/{itinerary_id}/export")
def export_itinerary(
    itinerary_id: int,
    format: str = "text",
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    it = _load_owned(db, itinerary_id, user)
    if format == "json":
        return svc.to_detail(it)
    if format == "local_card":
        return {"itinerary_id": it.id, "cards": build_local_card(it.plan_json)}
    return PlainTextResponse(build_export_text(it.plan_json, it.locale, it.request_json))


@router.get("/{itinerary_id}/local-card")
def local_card(
    itinerary_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    it = _load_owned(db, itinerary_id, user)
    return {"itinerary_id": it.id, "cards": build_local_card(it.plan_json)}


def _now_iso() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat()


def _snapshot_i18n(plan: dict, locale: str) -> dict[str, str]:
    """离线快照携带的本地化文案（生成时随 plan 一并下发，断网可读）。"""
    tpl = {
        "zh-CN": {"day": "第{n}天", "stop": "第{seq}站", "arrive": "{arrive}到达"},
        "vi-VN": {"day": "Ngày {n}", "stop": "Điểm {seq}", "arrive": "{arrive} đến"},
        "en": {"day": "Day {n}", "stop": "Stop {seq}", "arrive": "arrive {arrive}"},
        "th-TH": {"day": "วันที่ {n}", "stop": "จุด {seq}", "arrive": "ถึง {arrive}"},
    }.get(locale, {})
    out: dict[str, str] = {}
    for day in plan.get("days", []):
        out[f"day.{day.get('day_index')}"] = tpl.get("day", "Day {n}").format(n=day.get("day_index"))
        for stop in day.get("stops", []):
            out[f"stop.{day.get('day_index')}.{stop.get('seq')}"] = tpl.get("stop", "Stop {seq}").format(seq=stop.get("seq"))
    return out
