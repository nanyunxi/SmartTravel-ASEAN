"""调度器（设计文档 §5.6 / §14.1）。

独立进程运行（replicas=1），只做两件事：
1. **记忆整理**（每 5 分钟）：扫"活跃但 10 分钟无新消息"的会话，用 DeepSeek 只输出摘要 JSON，
   失败不重试、下一轮再试。
2. **7 天清理**（每 1 小时）：删过期 user_memory；删 last_active_at 超 7 天的会话，
   级联删除 messages/segments，关联 itineraries.conversation_id 置空（行程保留）。

**不随 API worker 启动**：避免 2 个 worker 各跑一份导致重复整理/重复清理。
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from datetime import UTC, datetime, timedelta

from apscheduler.schedulers.blocking import BlockingScheduler
from sqlalchemy import delete, func
from sqlalchemy.orm import Session

from app.core.db import session_scope
from app.llm.agent import complete
from app.models import Conversation, Itinerary, Message, Segment, User, UserMemory

logger = logging.getLogger("zhiyou.scheduler")

IMMUNE_INTERVAL_MIN = 10          # 会话活跃后 10 分钟内不再整理
RETENTION_DAYS = 7                # 会话与长期记忆保留天数


# ---------------- 清理 ----------------

def cleanup_expired(db: Session) -> dict[str, int]:
    """删除过期 user_memory 与超期会话（行程保留，conversation_id 置空）。"""
    now = datetime.now(UTC)
    cutoff = now - timedelta(days=RETENTION_DAYS)

    mem = db.execute(delete(UserMemory).where(UserMemory.expires_at < now)).rowcount
    stale_convs = db.query(Conversation).filter(Conversation.last_active_at < cutoff).all()
    conv_ids = [c.id for c in stale_convs]
    msgs = 0
    if conv_ids:
        msgs = db.execute(delete(Message).where(Message.conversation_id.in_(conv_ids))).rowcount
        db.execute(delete(Segment).where(Segment.conversation_id.in_(conv_ids)))
    # 行程保留，仅解除会话关联（§5.6 清理口径）
    for it in db.query(Itinerary).filter(Itinerary.conversation_id.in_(conv_ids)).all():
        it.conversation_id = None
    for c in stale_convs:
        c.status = "archived"
    db.flush()
    return {"memory_deleted": int(mem), "conversations_archived": len(conv_ids), "messages_deleted": int(msgs)}


# ---------------- 整理 ----------------

def _is_settled(db: Session, conv_id: int, now: datetime, interval_min: int = IMMUNE_INTERVAL_MIN) -> bool:
    conv = db.get(Conversation, conv_id)
    if conv is None or conv.status != "active":
        return False
    last_msg = db.query(func.max(Message.created_at)).filter(Message.conversation_id == conv_id).scalar()
    if last_msg is None:
        return False
    last = last_msg if last_msg.tzinfo else last_msg.replace(tzinfo=UTC)
    return (now - last) >= timedelta(minutes=interval_min)


def _parse_summary(raw: str) -> dict:
    m = re.search(r"\{.*\}", raw, re.S)
    if not m:
        raise ValueError("no json in model output")
    return json.loads(m.group(0))


async def _do_summarize(db: Session, conv: Conversation) -> bool:
    """用 DeepSeek 整理会话为偏好摘要 JSON；只输出摘要 JSON，失败不重试。"""
    msgs = db.query(Message).filter(Message.conversation_id == conv.id).order_by(Message.id).limit(12).all()
    transcript = "\n".join(f"{m.role}: {json.dumps(m.content_json, ensure_ascii=False)}" for m in msgs)
    try:
        raw, _usage = await complete([{"role": "user", "content": (
            "把下面这段旅行对话整理为偏好摘要，只输出 JSON：\n"
            '{"preference":"...","tags":[],"evidence_turns":[]}\n'
            "不要出现对话中没有的明确数字。\n\n对话：\n" + transcript
        )}], json_mode=True)
        data = _parse_summary(raw)
        user = db.get(User, conv.user_id) if conv.user_id else None
        if user is None or not user.memory_enabled:
            return True
        db.add(UserMemory(
            user_id=user.id, kind="preference", content_md=data.get("preference", ""),
            tags=list(data.get("tags", [])), evidence_message_ids=[m.id for m in msgs],
            expires_at=datetime.now(UTC) + timedelta(days=RETENTION_DAYS),
        ))
        db.flush()
        return True
    except Exception as exc:
        logger.warning("memory summarize failed", extra={"extra_fields": {"conv_id": conv.id, "err": str(exc)}})
        return False


def run_summarize(db: Session) -> dict[str, int]:
    """扫活跃且 10 分钟无新消息的会话，逐条整理（同步包装异步 LLM 调用）。

    提交粒度下放到每个会话处理完即 commit：单个会话整理失败（返回 False）只影响该会话，
    不回滚整批已成功的会话（原有 per-conversation try/except 语义保持）。
    """
    now = datetime.now(UTC)
    convs = db.query(Conversation).filter(Conversation.status == "active").all()
    ok = 0
    for c in convs:
        if not _is_settled(db, c.id, now):
            continue
        if c.user_id is None:
            continue  # 匿名会话不写长期记忆（§5.6）
        try:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            summarized = loop.run_until_complete(_do_summarize(db, c))
        except Exception as exc:
            logger.warning("summarize conversation failed",
                           extra={"extra_fields": {"conv_id": c.id, "err": str(exc)}})
            summarized = False
        finally:
            asyncio.set_event_loop(None)
        if summarized:
            ok += 1
            db.commit()  # 单会话落库，失败会话不影响已成功的
    return {"summarized": ok}


def run_cleanup(db: Session) -> dict[str, int]:
    return cleanup_expired(db)


# ---------------- 入口 ----------------

def create_scheduler() -> BlockingScheduler:
    sched = BlockingScheduler()
    sched.add_job(lambda: _job_summarize(), "interval", minutes=5, id="summarize", coalesce=True)
    sched.add_job(lambda: _job_cleanup(), "interval", hours=1, id="cleanup", coalesce=True)
    return sched


def _job_summarize() -> None:
    try:
        with session_scope() as db:
            run_summarize(db)
    except Exception as exc:
        logger.error("summarize job failed", extra={"extra_fields": {"err": str(exc)}})


def _job_cleanup() -> None:
    try:
        with session_scope() as db:
            run_cleanup(db)
    except Exception as exc:
        logger.error("cleanup job failed", extra={"extra_fields": {"err": str(exc)}})


def main() -> None:
    from app.core.logging import setup_logging

    setup_logging()
    sched = create_scheduler()
    logger.info("scheduler started")
    try:
        sched.start()
    except (KeyboardInterrupt, SystemExit):
        logger.info("scheduler stopped")


if __name__ == "__main__":
    main()
