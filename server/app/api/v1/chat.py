"""会话与消息接口：CRUD + SSE 流式（§7.3 / §7.4 / §11.3）。

- POST /conversations/{id}/messages 返回 text/event-stream，固定 11 种事件。
- 断流重连携带 Last-Event-ID，服务端补发未完成事件（最多 30 秒）。
- `ask` / `conflict` 后紧跟 `done{awaiting_user:true}` 并立即关闭流（§7.4 终止规则）。
"""
from __future__ import annotations

import json
from typing import Any, AsyncIterator

from fastapi import APIRouter, Depends, Header
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_owner
from app.core.db import get_db
from app.core.errors import ApiError
from app.services import chat as chat_svc

router = APIRouter(tags=["conversations"])


class ConversationIn(BaseModel):
    title: str | None = Field(default=None, max_length=60)
    locale: str | None = None


class ConversationPatch(BaseModel):
    title: str | None = Field(default=None, max_length=60)
    status: str | None = None


class MessageIn(BaseModel):
    content: str | None = Field(default=None, max_length=2000)
    text: str | None = Field(default=None, max_length=2000)
    choice: dict | None = None
    conflict_choice: dict | None = None
    input_type: str = "text"
    locale: str | None = None


class SegmentPatch(BaseModel):
    marker: str | None = Field(default=None, max_length=40)
    collapsed: bool | None = None


def _sse(event: str, data: dict, seq: int | None = None) -> str:
    lines: list[str] = []
    if seq is not None:
        lines.append(f"id: {seq}")
    lines.append(f"event: {event}")
    lines.append(f"data: {json.dumps(data, ensure_ascii=False)}")
    return "\n".join(lines) + "\n\n"


# ---------------- 会话 CRUD ----------------

@router.get("/conversations")
def list_conversations(
    db: Session = Depends(get_db),
    owner: dict = Depends(get_owner),
) -> list[dict]:
    convs = chat_svc.list_conversations(db, owner)
    return [_conv_out(c) for c in convs]


@router.post("/conversations")
def create_conversation(
    body: ConversationIn,
    db: Session = Depends(get_db),
    owner: dict = Depends(get_owner),
) -> dict:
    locale = body.locale or (owner.get("user") and owner["user"].locale) or "vi-VN"
    conv = chat_svc.new_conversation(db, {"user_id": owner.get("user_id"), "guest_id": owner.get("guest_id")}, locale, body.title)
    return _conv_out(conv)


@router.get("/conversations/{conv_id}")
def get_conversation(
    conv_id: int,
    db: Session = Depends(get_db),
    owner: dict = Depends(get_owner),
) -> dict:
    conv = chat_svc.get_conversation(db, owner, conv_id)
    return {
        "conversation": _conv_out(conv),
        "messages": [_msg_out(m) for m in chat_svc.list_messages(db, conv_id)],
    }


@router.patch("/conversations/{conv_id}")
def patch_conversation(
    conv_id: int,
    body: ConversationPatch,
    db: Session = Depends(get_db),
    owner: dict = Depends(get_owner),
) -> dict:
    conv = chat_svc.get_conversation(db, owner, conv_id)
    chat_svc.update_conversation(db, conv, body.title, body.status)
    return _conv_out(conv)


# ---------------- 消息 ----------------

@router.get("/conversations/{conv_id}/messages")
def list_messages(
    conv_id: int,
    limit: int = 50,
    db: Session = Depends(get_db),
    owner: dict = Depends(get_owner),
) -> list[dict]:
    chat_svc.get_conversation(db, owner, conv_id)
    return [_msg_out(m) for m in chat_svc.list_messages(db, conv_id, limit)]


@router.post("/conversations/{conv_id}/messages")
async def send_message(
    conv_id: int,
    body: MessageIn,
    db: Session = Depends(get_db),
    owner: dict = Depends(get_owner),
    last_event_id: str | None = Header(default=None, alias="Last-Event-ID"),
) -> StreamingResponse:
    conv = chat_svc.get_conversation(db, owner, conv_id)

    if body.conflict_choice is not None:
        input_dict: dict[str, Any] = {"conflict_choice": body.conflict_choice}
    elif body.choice is not None:
        input_dict = {"choice": body.choice}
    else:
        input_dict = {"text": (body.content or body.text or "").strip()}

    replay_seq = int(last_event_id) if last_event_id and last_event_id.isdigit() else 0

    async def gen() -> AsyncIterator[str]:
        for ev in chat_svc.replay_events(conv_id, replay_seq):
            yield _sse(ev["event"], ev["data"])
        try:
            async for ev in chat_svc.run_stream(db, conv, input_dict, owner):
                yield _sse(ev["event"], ev["data"], ev.get("id"))
        except ApiError as exc:
            yield _sse("error", {"code": exc.code, "message": exc.message})
        finally:
            chat_svc.clear_stream_log(conv_id)

    return StreamingResponse(
        gen(), media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# ---------------- 分段 / 时间轴 ----------------

@router.get("/conversations/{conv_id}/segments")
def list_segments(
    conv_id: int,
    db: Session = Depends(get_db),
    owner: dict = Depends(get_owner),
) -> list[dict]:
    chat_svc.get_conversation(db, owner, conv_id)
    return [_seg_out(s) for s in chat_svc.list_segments(db, conv_id)]


@router.patch("/segments/{seg_id}")
def patch_segment(
    seg_id: int,
    body: SegmentPatch,
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
) -> dict:
    seg = chat_svc.patch_segment(db, seg_id, body.marker, body.collapsed)
    return _seg_out(seg)


@router.get("/conversations/{conv_id}/timeline")
def timeline(
    conv_id: int,
    db: Session = Depends(get_db),
    owner: dict = Depends(get_owner),
) -> list[dict]:
    chat_svc.get_conversation(db, owner, conv_id)
    return chat_svc.timeline_nodes(db, conv_id)


# ---------------- 序列化 ----------------

def _conv_out(conv) -> dict:
    return {
        "id": conv.id, "user_id": conv.user_id, "guest_id": conv.guest_id, "title": conv.title,
        "status": conv.status, "last_active_at": conv.last_active_at.isoformat(),
        "created_at": conv.created_at.isoformat(), "slots": conv.slots, "ask_round": conv.ask_round,
    }


def _msg_out(msg) -> dict:
    return {
        "id": msg.id, "conversation_id": msg.conversation_id, "role": msg.role,
        "content_json": msg.content_json, "locale": msg.locale, "detected_locale": msg.detected_locale,
        "segment_id": msg.segment_id, "created_at": msg.created_at.isoformat(),
    }


def _seg_out(seg) -> dict:
    return {
        "id": seg.id, "conversation_id": seg.conversation_id, "marker": seg.marker,
        "start_message_id": seg.start_message_id, "end_message_id": seg.end_message_id,
        "collapsed": seg.collapsed,
    }
