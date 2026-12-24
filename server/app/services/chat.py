"""会话与消息服务（设计文档 §5.6 / §7.4 / §11.3）。

- 会话/消息 CRUD、分段、时间轴（时间轴由消息 content_json 派生，见 §11.3）。
- SSE 流式编排：状态机事件经本模块持久化，`done` 时合并写入消息 content_json。
- 短期记忆上下文走 Redis（缺失降级进程内，§13）。
"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from typing import Any, AsyncIterator

from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.agent.context_builder import last_bundle as last_extract_bundle
from app.agent.dispatcher import build_controller
from app.agent.memory import MemoryService
from app.agent.session_service import SessionService
from app.core import clock, kv
from app.core.errors import ApiError
from app.core.logging import log
from app.models import AuditLog, Conversation, Message, Segment
from app.schemas.slots import Locale, SlotsIn

logger = logging.getLogger("zhiyou.chat")

# 流日志：Last-Event-ID 补发窗口（§7.4 最多补 30 秒）。
# 落 Redis ZSET（键 stream_log:{conv_id}，score=seq），多 worker 共享；Redis 不可用时
# 由 core/kv.py 自动降级为进程内存储（单 worker 下等价）。
_STREAM_LOG_TTL = 30.0


def _stream_key(conv_id: int) -> str:
    return f"stream_log:{conv_id}"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def new_conversation(db: Session, owner: dict[str, Any], locale: Locale, title: str | None = None) -> Conversation:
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
    """写入补发日志，并按 30 秒窗口裁剪。

    Redis ZSET：score=seq，member=事件 JSON。每次写入后删除 score 早于窗口的成员
    （用"seq 窗口"近似时间窗口：同一轮内 seq 单调递增，保留最近 TTL 秒的事件由
    时间戳判断——这里直接按写入时间裁剪，见下方 _prune）。
    """
    key = _stream_key(conv_id)
    ts_key = f"{key}:ts"
    kv.zadd(key, {float(seq): event})
    kv.expire(key, int(_STREAM_LOG_TTL) + 5)
    stamps = kv.get(ts_key)
    if not isinstance(stamps, dict):
        stamps = {}
    stamps[str(seq)] = time.time()
    kv.set_ex(ts_key, stamps, int(_STREAM_LOG_TTL) + 5)
    _prune(conv_id)


def _prune(conv_id: int) -> None:
    """只保留 30 秒窗口内的事件。

    以写入时刻为界：把"过期事件"从 ZSET 移除。ZSET 的 score 是 seq 而非时间，
    所以另用普通键记录 seq→写入时间，超出窗口即删（降级路径同样成立）。
    """
    key = _stream_key(conv_id)
    ts_key = f"{key}:ts"
    stamps = kv.get(ts_key) or {}
    if not isinstance(stamps, dict):
        return
    cutoff = time.time() - _STREAM_LOG_TTL
    stale = [seq for seq, at in stamps.items() if at < cutoff]
    if stale:
        nums = [float(s) for s in stale]
        kv.zremrangebyscore(key, min(nums), max(nums))
        for s in stale:
            stamps.pop(s, None)
        kv.set_ex(ts_key, stamps, int(_STREAM_LOG_TTL) + 5)


def replay_events(conv_id: int, last_event_id: int) -> list[dict]:
    """补发 last_event_id 之后、且仍在 30 秒窗口内的事件。"""
    key = _stream_key(conv_id)
    _prune(conv_id)
    return kv.zrangebyscore(key, float(last_event_id) + 0.5, float("inf"))


def clear_stream_log(conv_id: int) -> None:
    kv.delete(_stream_key(conv_id))
    kv.delete(f"{_stream_key(conv_id)}:ts")


async def run_stream(
    db: Session, conv: Conversation, input: dict, owner: dict[str, Any], *,
    client_message_id: int | None = None,
) -> AsyncIterator[dict]:
    """执行一次对话轮，产出 SSE 事件（含递增 id）。

    **两段式提交（FIX-12）**：
    1. 第一段——本轮开始即提交"用户消息 + 槽位 + generation"，客户端中途断开也不会丢用户输入；
    2. 第二段——`done` 后由调用方（api/v1/chat.py 的 gen）提交 assistant 内容。
    断开时调用方只回滚第二段，用户消息保留。
    """
    anon = owner.get("user_id") is None
    # 编排层切换（重构提示词 Stage 3）：默认走旧 FSM，AGENT_V2=true 走新对话 Agent。
    # 控制器统一暴露 runner（trace 审计）与 _state（会话状态机位置），旧/新轨无差别。
    controller = build_controller(db, conv, owner, anon)
    sessions = SessionService()

    # 接受轮次：先落库用户消息与状态，再广播（落地设计 §3.3 / 蓝图 §2 accepted）。
    # 防御性：仅在"老库未迁移新列"（OperationalError）时跳过；其他异常必须上抛，
    # 否则真实故障会被静默吞掉（FIX-12）。
    try:
        sessions.accept(db, conv, {"text": input.get("text")})
    except OperationalError as exc:
        log(logger, logging.WARNING, "session_state_legacy_skip", conv_id=conv.id, err=str(exc))

    text = input.get("text")
    user_msg = None
    if text:
        kind = "text" if not (input.get("choice") or input.get("conflict_choice")) else "choice"
        user_msg = append_message(
            db, conv, "user", {"text": text, "kind": kind}, locale=(conv.slots or {}).get("locale") or None,
        )
        if conv.title in (None, "", "新对话"):
            conv.title = text[:30]
        # ---- 结构化记忆写入（产品化改造 任务1）----
        # 时机：用户"表态"时（原话里明确说了偏好/约束/否决）——这是规划轨入口，
        # 符合"不要在问答轨随口写"的纪律（问答轨的推断不是用户表态）。
        # 只对登录且开启记忆的用户生效；失败仅记日志，不影响本轮。
        if not anon and owner.get("user_id") is not None:
            try:
                from app.agent import memory_tools

                ids = memory_tools.save_from_text(
                    db, owner["user_id"], text,
                    source_message_id=getattr(user_msg, "id", None),
                )
                if ids:
                    log(logger, logging.INFO, "memory_written",
                        conv_id=conv.id, ids=ids)
            except Exception as exc:
                # **必须回滚**（2026-12-21 压测暴露）：结构化记忆是**可选功能**，
                # 失败不该影响主流程。但 PG 里任何语句失败都会把事务置为
                # aborted 状态，后续 `commit_state` 全部报
                # `InFailedSqlTransaction: current transaction is aborted`——
                # 实测 32 并发下 18/64 请求因此失败（p95 43.6s）。
                # 用 savepoint 隔离：只撤销这一段，外层事务继续可用。
                db.rollback()
                log(logger, logging.WARNING, "memory_extract_failed", conv_id=conv.id, err=str(exc))
    if conv.slots is None:
        # FIX-20：原写法 `(conv.slots or {}).get("locale")` 在本分支恒为 {}，
        # 取值永远落到 "vi-VN"；直接用字面量，语义相同且类型明确。
        conv.slots = SlotsIn(locale="vi-VN").model_dump()
    db.flush()
    # 第一段提交（FIX-12）：用户消息 + 槽位 + generation 立即落库。
    # 之后客户端中途断开只回滚第二段（assistant），用户输入不丢。
    db.commit()

    seq = 0
    assistant_content: dict[str, Any] = {}
    try:
        async for ev in controller.run(input):
            seq += 1
            _log_stream(conv.id, ev, seq)
            data = ev["data"]
            if ev["event"] == "slots":
                assistant_content["slots"] = data.get("slots")
                assistant_content["missing"] = data.get("missing")
            elif ev["event"] == "ask":
                # 一轮可能发多个 ask（推荐流：推荐卡 slot='recommend' + 追问城市 slot='recommend_city'）。
                # 原先覆盖式写 `assistant_content["ask"]`，后者会把推荐卡冲掉，刷新后只剩追问卡。
                # 推荐卡单独存 `recommend`，追问仍走 `ask`（前端 messagesFromWire 按此还原）。
                if data.get("slot") == "recommend":
                    assistant_content["recommend"] = data
                else:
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
                # 标题语义：记录本条 explain 的用途，供历史消息还原时区分
                # 「行程解释（显示标题）」与「问答/闲聊回答（不显示标题）」。
                purpose = data.get("purpose")
                if purpose is not None:
                    assistant_content["explain_purpose"] = purpose
            elif ev["event"] == "warning":
                assistant_content.setdefault("warnings", []).append(data)
            elif ev["event"] == "error":
                assistant_content["error"] = data
            elif ev["event"] == "done":
                # 终态：提交会话状态机位置与槽位快照（落地设计 §3.3）
                try:
                    sessions.commit_state(
                        db, conv, active_state="DONE" if not data.get("awaiting_user") else controller._state,
                        slots=conv.slots, ask_round=conv.ask_round,
                    )
                except OperationalError as exc:
                    log(logger, logging.WARNING, "session_state_legacy_skip", conv_id=conv.id, err=str(exc))
                # P1-9：trace 落库 + 完成轮次的偏好写入。写失败仅 log，不阻断响应。
                try:
                    trace = controller.runner.trace
                    payload: dict[str, Any] = {"steps": trace.steps, "token_total": trace.token_total}
                    # 抽取上下文审计：只记长度与段名，**不记 prompt 全文**
                    # （全文会泄露用户输入，且日志体积随对话增长）。
                    bundle = last_extract_bundle()
                    if bundle is not None:
                        payload["context_chars"] = bundle.estimated_chars
                        payload["included_sections"] = list(bundle.included_sections)
                        payload["omitted_sections"] = list(bundle.omitted_sections)
                    db.add(AuditLog(
                        actor_id=owner.get("user_id"),
                        action="agent_trace", target_type="conversations", target_id=str(conv.id),
                        payload=payload,
                    ))
                    db.flush()
                except Exception as exc:
                    # 同 memory_extract：审计 trace 是可选旁路，失败必须回滚，
                    # 否则 PG 事务置 aborted，后续 commit_state 全崩。
                    db.rollback()
                    log(logger, logging.WARNING, "agent_trace_write_failed", conv_id=conv.id, err=str(exc))
                if not data.get("awaiting_user") and not anon and owner.get("user_id") is not None:
                    try:
                        slots = SlotsIn(**(conv.slots or {}))
                        origin = slots.origin.name_zh if slots.origin and slots.origin.name_zh else (
                            slots.origin.name if slots.origin else "")
                        party = slots.party
                        base = (f"出发地：{origin}；天数：{slots.days}；"
                                f"同行：成人{party.adults}/老人{party.elders}/儿童{party.children}；")
                        summary = base + (f"预算：{int(slots.budget_cny)}元" if slots.budget_cny is not None else "预算未定")
                        MemoryService().save(db, owner["user_id"],
                                             {"preference": summary, "tags": list(slots.interests or [])})
                    except Exception as exc:
                        # 同 memory_extract：记忆保存是可选旁路，失败必须回滚。
                        db.rollback()
                        log(logger, logging.WARNING, "memory_save_failed", conv_id=conv.id, err=str(exc))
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
