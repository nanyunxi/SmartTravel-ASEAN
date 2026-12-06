"""会话与消息服务（设计文档 §5.6 / §7.4 / §11.3）。

- 会话/消息 CRUD、分段、时间轴（时间轴由消息 content_json 派生，见 §11.3）。
- SSE 流式编排：状态机事件经本模块持久化，`done` 时合并写入消息 content_json。
- 短期记忆上下文走 Redis（缺失降级进程内，§13）。
"""
from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from typing import Any, AsyncIterator

from sqlalchemy.orm import Session

from app.agent.fsm import AgentFSM
from app.agent.session_service import SessionService
from app.core import clock
from app.core.errors import ApiError
from app.models import Conversation, Message, Segment
from app.schemas.slots import SlotsIn

# 流日志：Last-Event-ID 补发窗口（§7.4 最多补 30 秒）。生产多 worker 应落 Redis。
_STREAM_LOG: dict[int, list[dict]] = {}
_STREAM_LOG_TTL = 30.0


def _now() -> datetime:
    return datetime.now(timezone.utc)


def new_conversation(db: Session, owner: dict[str, Any], locale: str, title: str | None = None) -> Conversation:
    conv = Conversation(
        user_id=owner.get("user_id"), guest_id=owner.get("guest_id"),
        title=title or "新对话", status="active", last_active_at=_now(),
        slots=SlotsIn(locale=locale, start_date=clock.today_iso()).model_dump(),
        ask_round=0,
    )
    db.add(conv)
    db.flush()
    return conv


def list_conversations(db: Session, owner: dict[str, Any]) -> list[Conversation]:
    q = db.query(Conversation).filter(Conversation.status == "active")
    if owner.get("user_id") is not None:
        q = q.filter(Conversation.user_id == owner["user_id"])
    else:
        q = q.filter(Conversation.guest_id == owner["guest_id"])
    return q.order_by(Conversation.last_active_at.desc()).limit(100).all()


def get_conversation(db: Session, owner: dict[str, Any], conv_id: int) -> Conversation:
    conv = db.get(Conversation, conv_id)
    if conv is None:
        raise ApiError("NOT_FOUND", "会话不存在")
    if owner.get("user_id") is not None:
        if conv.user_id != owner["user_id"]:
            raise ApiError("AUTH_FORBIDDEN", "无权访问该会话")
    elif conv.guest_id != owner.get("guest_id"):
        raise ApiError("AUTH_FORBIDDEN", "无权访问该会话")
    return conv


def update_conversation(db: Session, conv: Conversation, title: str | None = None, status: str | None = None) -> Conversation:
    if title is not None:
        conv.title = title
    if status in ("active", "archived"):
        conv.status = status
    conv.last_active_at = _now()
    db.flush()
    return conv


def append_message(db: Session, conv: Conversation, role: str, content: dict[str, Any],
                   locale: str | None = None, detected_locale: str | None = None,
                   kind: str | None = None) -> Message:
    content = dict(content)
    if kind:
        content.setdefault("kind", kind)
    msg = Message(
        conversation_id=conv.id, role=role, content_json=content, locale=locale,
        detected_locale=detected_locale, created_at=_now(),
    )
    db.add(msg)
    db.flush()
    conv.last_active_at = _now()
    return msg


def list_messages(db: Session, conv_id: int, limit: int = 50) -> list[Message]:
    return db.query(Message).filter(Message.conversation_id == conv_id).order_by(Message.id.desc()).limit(limit).all()


def list_segments(db: Session, conv_id: int) -> list[Segment]:
    return db.query(Segment).filter(Segment.conversation_id == conv_id).order_by(Segment.id).all()


def patch_segment(db: Session, seg_id: int, marker: str | None = None, collapsed: bool | None = None) -> Segment:
    seg = db.get(Segment, seg_id)
    if seg is None:
        raise ApiError("NOT_FOUND", "分段不存在")
    if marker is not None:
        seg.marker = marker
    if collapsed is not None:
        seg.collapsed = collapsed
    db.flush()
    return seg


def timeline_nodes(db: Session, conv_id: int) -> list[dict]:
    """时间轴节点由消息派生（§11.3）：plan/conflict/ask 等标记消息映射为节点。"""
    nodes: list[dict] = []
    for msg in db.query(Message).filter(Message.conversation_id == conv_id).order_by(Message.id).all():
        content = msg.content_json or {}
        # 新写入的消息带 kind；历史消息（早期未写 kind）按内容字段兜底派生，
        # 避免时间轴恒空（P1 缺陷）。
        kind = content.get("kind")
        if not kind and content.get("plan") is not None:
            kind = "plan"
        itinerary_id = content.get("itinerary_id")
        if kind == "plan":
            nodes.append({
                "id": f"plan_{msg.id}", "type": "plan_created", "message_id": msg.id,
                "itinerary_id": itinerary_id, "label": "生成行程", "at": msg.created_at.isoformat(),
            })
        elif kind == "replan":
            nodes.append({
                "id": f"replan_{msg.id}", "type": "replan", "message_id": msg.id,
                "itinerary_id": itinerary_id, "label": "局部重排", "at": msg.created_at.isoformat(),
            })
        elif kind == "lock":
            nodes.append({
                "id": f"lock_{msg.id}", "type": "lock", "message_id": msg.id,
                "itinerary_id": itinerary_id, "label": "锁定", "at": msg.created_at.isoformat(),
            })
    return nodes


# ---------------- SSE 流 ----------------

def _log_stream(conv_id: int, event: dict, seq: int) -> None:
    _STREAM_LOG.setdefault(conv_id, []).append({"seq": seq, "at": time.time(), "event": event})
    # 只保留 30 秒窗口
    cutoff = time.time() - _STREAM_LOG_TTL
    _STREAM_LOG[conv_id] = [e for e in _STREAM_LOG[conv_id] if e["at"] >= cutoff]


def replay_events(conv_id: int, last_event_id: int) -> list[dict]:
    cutoff = time.time() - _STREAM_LOG_TTL
    return [e["event"] for e in _STREAM_LOG.get(conv_id, []) if e["seq"] > last_event_id and e["at"] >= cutoff]


def clear_stream_log(conv_id: int) -> None:
    _STREAM_LOG.pop(conv_id, None)


async def run_stream(
    db: Session, conv: Conversation, input: dict, owner: dict[str, Any], *,
    client_message_id: int | None = None,
) -> AsyncIterator[dict]:
    """执行一次对话轮，产出 SSE 事件（含递增 id）。

    用户消息先落库；`done` 时把本轮 assistant 内容合并写入消息 content_json。
    """
    anon = owner.get("user_id") is None
    fsm = AgentFSM(db, conv, anon=anon, user_id=owner.get("user_id"), guest_id=owner.get("guest_id"))
    sessions = SessionService()

    # 接受轮次：先落库用户消息与状态，再广播（落地设计 §3.3 / 蓝图 §2 accepted）。
    # 防御性：老库未迁移新列时跳过，不影响既有对话链路。
    try:
        sessions.accept(db, conv, {"text": input.get("text")})
    except Exception:
        pass

    text = input.get("text")
    if text:
        kind = "text" if not (input.get("choice") or input.get("conflict_choice")) else "choice"
        user_msg = append_message(
            db, conv, "user", {"text": text, "kind": kind}, locale=(conv.slots or {}).get("locale") or None,
        )
        if conv.title in (None, "", "新对话"):
            conv.title = text[:30]
    if conv.slots is None:
        conv.slots = SlotsIn(locale=(conv.slots or {}).get("locale") or "vi-VN").model_dump()
    db.flush()

    seq = 0
    assistant_content: dict[str, Any] = {}
    try:
        async for ev in fsm.run(input):
            seq += 1
            _log_stream(conv.id, ev, seq)
            data = ev["data"]
            if ev["event"] == "slots":
                assistant_content["slots"] = data.get("slots")
                assistant_content["missing"] = data.get("missing")
            elif ev["event"] == "ask":
                assistant_content["ask"] = data
            elif ev["event"] == "conflict":
                assistant_content["conflict"] = data
            elif ev["event"] == "plan":
                assistant_content["kind"] = "plan"
                assistant_content["plan"] = data.get("plan")
                assistant_content["itinerary_id"] = data.get("itinerary_id")
            elif ev["event"] == "explain_delta":
                assistant_content.setdefault("explain_text", "")
                assistant_content["explain_text"] += data.get("text", "")
            elif ev["event"] == "warning":
                assistant_content.setdefault("warnings", []).append(data)
            elif ev["event"] == "error":
                assistant_content["error"] = data
            elif ev["event"] == "done":
                # 终态：提交会话状态机位置与槽位快照（落地设计 §3.3）
                try:
                    sessions.commit_state(
                        db, conv, active_state="DONE" if not data.get("awaiting_user") else fsm._state,
                        slots=conv.slots, ask_round=conv.ask_round,
                    )
                except Exception:
                    pass
            yield {**ev, "id": seq}
    except ApiError as exc:
        seq += 1
        ev = {"event": "error", "data": {"code": exc.code, "message": exc.message}}
        _log_stream(conv.id, ev, seq)
        yield {**ev, "id": seq}
        return

    # 持久化 assistant 消息（done 合并 slots/plan/conflict/explain，§7.4）
    if assistant_content:
        append_message(db, conv, "assistant", assistant_content, locale=(conv.slots or {}).get("locale") or None)
    db.flush()
