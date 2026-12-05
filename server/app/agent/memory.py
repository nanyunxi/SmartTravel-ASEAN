"""上下文记忆与偏好校准（落地设计 §10，蓝图 §9）。

三层存储由既有 scheduler（清理）与 tools（召回/保存）承载；本模块补：
- 召回注入并标注"仅作参考，不作为行程事实"；
- 偏好校准：管理端反馈"采纳/驳回"调整召回权重（以 confidence 承载）；
- 只输出摘要 JSON，不写自由文本；失败不重试。

存储映射（蓝图 §9.1）：
- 短期：Redis `conv:{id}:ctx`（TTL 2h，滚动续期）——接口层实现；
- 长期：PG `user_memory`（7 天 expires_at）——本模块；
- 会话：PG `conversations`/`messages`/`segments`（7 天）——scheduler 清理。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import FactFeedback, User, UserMemory


class MemoryService:
    """长期记忆的召回、保存与偏好校准。"""

    def recall(self, db: Session, user_id: int, keywords: list[str], limit: int | None = None) -> list[dict]:
        """召回相关偏好，注入时标注"仅作参考，不作为行程事实"。"""
        s = get_settings()
        if not s.memory_enabled_agent or user_id is None:
            return []
        limit = limit or s.memory_recall_limit
        rows = (
            db.query(UserMemory)
            .filter(UserMemory.user_id == user_id, UserMemory.expires_at > datetime.now(timezone.utc))
            .order_by(UserMemory.confidence.desc(), UserMemory.id.desc())
            .limit(limit)
            .all()
        )
        return [
            {
                "id": m.id, "kind": m.kind, "content_md": m.content_md,
                "tags": m.tags or [], "confidence": float(m.confidence) if m.confidence is not None else None,
                "evidence_message_ids": m.evidence_message_ids or [],
                "note": "仅作参考，不作为行程事实",
            }
            for m in rows
        ]

    def save(self, db: Session, user_id: int, summary_json: dict[str, Any],
             evidence_message_ids: list[int] | None = None, days: int | None = None) -> bool:
        """只输出摘要 JSON {preference, evidence_turns[]}，不写自由文本；失败不重试。"""
        s = get_settings()
        if not s.memory_enabled_agent or user_id is None:
            return False
        user = db.get(User, user_id)
        if user is None or not user.memory_enabled:
            return False
        days = days or s.memory_retention_days
        summary = str(summary_json.get("preference", ""))
        db.add(UserMemory(
            user_id=user_id, kind="preference", content_md=summary,
            tags=list(summary_json.get("tags") or []),
            evidence_message_ids=evidence_message_ids or [],
            confidence=1.0,
            expires_at=datetime.now(timezone.utc) + timedelta(days=days),
        ))
        db.flush()
        return True

    def calibrate(self, db: Session, feedback_id: int, action: str) -> dict[str, Any]:
        """偏好校准：采纳提升召回权重，驳回降权并记录（蓝图 §9.5）。"""
        fb = db.get(FactFeedback, feedback_id)
        if fb is None or fb.fact_id is None:
            return {"ok": False, "reason": "反馈不存在或无关联事实"}
        # 采纳/驳回只调整关联记忆的 confidence 权重，不直接改事实（防污染，§12.4）
        rows = (
            db.query(UserMemory)
            .filter(UserMemory.user_id == fb.user_id, UserMemory.expires_at > datetime.now(timezone.utc))
            .order_by(UserMemory.id.desc())
            .limit(5)
            .all()
        )
        affected = 0
        for m in rows:
            cur = float(m.confidence) if m.confidence is not None else 0.5
            if action == "accept":
                m.confidence = min(1.0, cur + 0.1)
                affected += 1
            elif action == "reject":
                m.confidence = max(0.0, cur - 0.2)
                affected += 1
        db.flush()
        return {"ok": True, "action": action, "memories_adjusted": affected}

    def forget_expired(self, db: Session) -> int:
        """删除过期记忆行（清理任务调用；scheduler 已有等价实现，此处供直接调用）。"""
        from sqlalchemy import delete

        n = db.execute(delete(UserMemory).where(UserMemory.expires_at < datetime.now(timezone.utc))).rowcount
        db.flush()
        return int(n)
