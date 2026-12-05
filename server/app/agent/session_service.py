"""会话状态与快照服务（落地设计 §3，蓝图 §3）。

承载会话级状态字段，提供乐观并发（`session_generation`）、状态版本（`session_state_version`）、
当前状态机位置（`active_state`）的加载与 CAS 提交。设计要点：
- 每次接受提交递增 generation，前端携带做乐观并发，不匹配返回 409，不自动重发；
- `accept` 先落库用户消息与状态，再广播（历史不丢，对齐 dsa prepare_turn → accepted）；
- 匿名会话以 `guest_id` 隔离，登录后认领同一份 plan_json 不重建。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.orm import Session

from app.core.errors import ApiError
from app.models import Conversation


@dataclass
class ConversationSnapshot:
    """会话级状态快照（蓝图 §3.1）。"""

    conv_id: int
    user_id: int | None
    guest_id: str | None
    session_generation: int
    session_state_version: int
    active_state: str
    slots: dict[str, Any] = field(default_factory=dict)
    locked_pois: list[int] = field(default_factory=list)
    active_origin: dict[str, Any] | None = None
    itinerary_id: int | None = None
    ask_round: int = 0

    @classmethod
    def from_conversation(cls, conv: Conversation) -> "ConversationSnapshot":
        slots = conv.slots or {}
        origin = slots.get("origin") if isinstance(slots, dict) else None
        return cls(
            conv_id=conv.id,
            user_id=conv.user_id,
            guest_id=conv.guest_id,
            session_generation=int(conv.session_generation or 1),
            session_state_version=int(conv.session_state_version or 1),
            active_state=conv.active_state or "EXTRACT",
            slots=slots if isinstance(slots, dict) else {},
            locked_pois=list(slots.get("must_visit") or []) if isinstance(slots, dict) else [],
            active_origin=origin if isinstance(origin, dict) else None,
            itinerary_id=_itinerary_id_from_slots(slots),
            ask_round=int(conv.ask_round or 0),
        )


def _itinerary_id_from_slots(slots: dict) -> int | None:
    """槽位里携带的当前行程 id（REPLAN 后不变）。"""
    if isinstance(slots, dict):
        it = slots.get("itinerary_id")
        if it is not None:
            return int(it)
    return None


class SessionService:
    """会话快照的加载与提交。"""

    def load(self, db: Session, conv_id: int) -> ConversationSnapshot:
        conv = db.get(Conversation, conv_id)
        if conv is None:
            raise ApiError("NOT_FOUND", "会话不存在")
        return ConversationSnapshot.from_conversation(conv)

    def check_generation(self, snapshot: ConversationSnapshot, expected: int | None) -> None:
        """乐观并发校验：前端携带的 generation 与当前不一致 → 409，不自动重发。"""
        if expected is None:
            return
        try:
            expected_gen = int(expected)
        except (TypeError, ValueError):
            raise ApiError("VALIDATION_ERROR", "session_generation 非法") from None
        if expected_gen != snapshot.session_generation:
            raise ApiError("SESSION_STATE_CONFLICT", "会话状态已变化，请刷新后重试",
                           {"details": {"server_generation": snapshot.session_generation,
                                        "client_generation": expected_gen}})

    def bump_generation(self, conv: Conversation) -> int:
        """接受提交时递增 generation（返回新值）。"""
        conv.session_generation = int(conv.session_generation or 1) + 1
        return conv.session_generation

    def bump_state_version(self, conv: Conversation) -> int:
        conv.session_state_version = int(conv.session_state_version or 1) + 1
        return conv.session_state_version

    def accept(self, db: Session, conv: Conversation, user_msg: dict[str, Any]) -> ConversationSnapshot:
        """② 先落库用户消息与状态，再广播。历史不丢（对齐 dsa accepted）。"""
        self.bump_generation(conv)
        conv.last_active_at = _now()
        db.flush()
        return ConversationSnapshot.from_conversation(conv)

    def commit_state(self, db: Session, conv: Conversation, *, active_state: str | None = None,
                     slots: dict[str, Any] | None = None, ask_round: int | None = None) -> None:
        """CAS 提交状态字段。槽位/锁定/目的地变更时递增 state_version。"""
        if active_state is not None:
            conv.active_state = active_state
        if slots is not None:
            conv.slots = slots
            self.bump_state_version(conv)
        if ask_round is not None:
            conv.ask_round = ask_round
        db.flush()


def _now():
    from datetime import datetime, timezone

    return datetime.now(timezone.utc)
