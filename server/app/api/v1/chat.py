"""会话与消息接口：CRUD + SSE 流式（§7.3 / §7.4 / §11.3）。

- POST /conversations/{id}/messages 返回 text/event-stream，固定 11 种事件。
- 断流重连携带 Last-Event-ID，服务端补发未完成事件（最多 30 秒）。
- `ask` / `conflict` 后紧跟 `done{awaiting_user:true}` 并立即关闭流（§7.4 终止规则）。
"""
from __future__ import annotations

import asyncio
import json
from typing import Any, AsyncIterator, cast

from fastapi import APIRouter, Depends, Header, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.agent.session_service import ConversationSnapshot, SessionService
from app.api.deps import get_current_user, get_owner
from app.core import ratelimit as rl
from app.core.config import get_settings
from app.core.db import get_db, new_session
from app.core.errors import ApiError
from app.core.net import client_ip
from app.core.quota import check_anon_quota
from app.core.ratelimit import check_rate_limit
from app.schemas.slots import Locale
from app.services import chat as chat_svc

router = APIRouter(tags=["conversations"])

# FIX-20：与 app.schemas.slots.Locale 的 Literal 取值保持一致（新增语种时同步）。
_LOCALES = ("zh-CN", "en", "vi-VN", "th-TH")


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
    # 结构化入口（首页五入口）：{intent, scope, city}。后端据此直接走推荐分支，
    # 不再解析自然语言文本。不传（None）时行为与原先完全一致。
    action: dict | None = None
    # 乐观并发（FIX-09）：前端可携带上次看到的 generation；不一致则 409。
    # 不传（None）放行，保持向后兼容。
    session_generation: int | None = None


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
    if locale not in _LOCALES:
        # SlotsIn.locale 是 Literal，非法值会抛 pydantic ValidationError（ValueError 子类）；
        # 在边界显式校验，返回 422 而不是让异常冒泡成 500。
        raise ApiError("VALIDATION_ERROR", "不支持的语种")
    # FIX-20：上一行的白名单校验已保证取值合法，但 mypy 不会据此收窄 str → Locale，
    # 这里用 cast 把"已校验"这件事显式告诉类型检查器（不改变运行时行为）。
    conv = chat_svc.new_conversation(
        db, {"user_id": owner.get("user_id"), "guest_id": owner.get("guest_id")},
        cast(Locale, locale), body.title,
    )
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
    request: Request,
    db: Session = Depends(get_db),
    owner: dict = Depends(get_owner),
    last_event_id: str | None = Header(default=None, alias="Last-Event-ID"),
) -> StreamingResponse:
    conv = chat_svc.get_conversation(db, owner, conv_id)

    # 乐观并发校验（FIX-09）：用请求到达时的快照比对，之后 run_stream 内 accept 才 bump。
    # 不传 generation 时放行（向后兼容）。
    SessionService().check_generation(ConversationSnapshot.from_conversation(conv), body.session_generation)

    # 匿名护栏（§13）：游客的每条消息都计入设备/IP 配额，堵住"只给
    # /itineraries/anonymous 计数、对话路径不限量"的绕过口子。登录用户不受影响。
    guest_id = owner.get("guest_id")
    if guest_id:
        check_anon_quota(guest_id, client_ip(request))

    # 限流（FIX-08）：登录用户此前零限流零预算，脚本可无限消耗 LLM 与求解资源。
    s = get_settings()
    user_id = owner.get("user_id")
    if user_id is not None:
        check_rate_limit(rl.user_key(user_id, "min"), s.user_rate_per_min, 60)
        check_rate_limit(rl.user_key(user_id, "day"), s.user_daily, 86400)
    elif guest_id:
        check_rate_limit(rl.guest_key(guest_id, "min"), s.guest_burst_per_min, 60)

    if body.conflict_choice is not None:
        input_dict: dict[str, Any] = {"conflict_choice": body.conflict_choice}
    elif body.choice is not None:
        input_dict = {"choice": body.choice}
    else:
        input_dict = {"text": (body.content or body.text or "").strip()}
        # 结构化入口：首页五入口把 {intent, scope, city} 直接传给编排层，
        # 避免后端去猜自然语言（点「景点」与点「开始规划」此前行为完全一样）。
        if body.action is not None:
            input_dict["action"] = body.action

    replay_seq = int(last_event_id) if last_event_id and last_event_id.isdigit() else 0

    async def gen() -> AsyncIterator[str]:
        """SSE 生成器（FIX-12 两段式提交语义）。

        - 第一段（用户消息 + 槽位 + generation）已在 run_stream 开头提交，断开也保留；
        - 第二段（assistant 内容）在本函数 finally 提交；
        - 客户端中途断开（CancelledError/GeneratorExit）时只回滚第二段，
          避免落库"用户消息在、assistant 残缺"的半轮状态。
        """
        # 请求级会话在返回 StreamingResponse 后、响应体开始流式之前就已被 get_db 收尾
        # （commit + close，FastAPI 依赖收尾先于生成器执行）。流内必须自开会话，否则本轮的
        # 会话槽位 / 标题 / 消息写入会落在已关闭的会话上、无法落库。
        stream_db = new_session()
        assistant_done = False
        try:
            conv_stream = chat_svc.get_conversation(stream_db, owner, conv_id)
            for ev in chat_svc.replay_events(conv_id, replay_seq):
                yield _sse(ev["event"], ev["data"])
            try:
                async for ev in chat_svc.run_stream(stream_db, conv_stream, input_dict, owner):
                    if ev["event"] == "done":
                        assistant_done = True
                    yield _sse(ev["event"], ev["data"], ev.get("id"))
            except ApiError as exc:
                yield _sse("error", {"code": exc.code, "message": exc.message})
        except (asyncio.CancelledError, GeneratorExit):
            # 客户端断开：只丢弃本轮 assistant 未完成部分（第一段已提交，用户输入保留）
            stream_db.rollback()
            chat_svc.clear_stream_log(conv_id)
            raise
        except Exception:
            stream_db.rollback()
            raise
        else:
            # 正常走完：提交第二段（assistant 内容）
            try:
                stream_db.commit()
            finally:
                chat_svc.clear_stream_log(conv_id)
        finally:
            # 断开/异常路径下也清理补发日志，避免残留 30 秒窗口数据
            if not assistant_done:
                chat_svc.clear_stream_log(conv_id)
            stream_db.close()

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
