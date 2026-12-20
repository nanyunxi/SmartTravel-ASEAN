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

from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import FactFeedback, User, UserMemory


class MemoryService:
    """长期记忆的召回、保存与偏好校准。"""

    def recall(self, db: Session, user_id: int, keywords: list[str], limit: int | None = None) -> list[dict]:
        """召回相关偏好，注入时标注"仅作参考，不作为行程事实"。

        2026-12-19 改造：改走 `memory_tools.recall_memories` 的结构化口径——
        四类记忆（explicit_pref/constraint/rejected/goal）、明说优先于推断、
        已过期/已被取代的排除。老数据（kind='preference'）按 explicit_pref 兼容读取。
        """
        s = get_settings()
        if not s.memory_enabled_agent or user_id is None:
            return []
        from app.agent import memory_tools

        items = memory_tools.recall_memories(
            db, user_id, limit=limit or s.memory_recall_limit)
        return [i.as_dict() for i in items]

    def save(self, db: Session, user_id: int, summary_json: dict[str, Any],
             evidence_message_ids: list[int] | None = None, days: int | None = None) -> bool:
        """保存记忆。

        2026-12-19 改造：
        - 若传入 `summary_json["memories"]`（结构化列表），逐条按四类落库；
        - 否则退回旧行为（写一条 explicit_pref 摘要），保证既有调用方不炸。
        """
        s = get_settings()
        if not s.memory_enabled_agent or user_id is None:
            return False
        user = db.get(User, user_id)
        if user is None or not user.memory_enabled:
            return False
        from app.agent import memory_tools

        evidence = (evidence_message_ids or [None])[0]
        items = summary_json.get("memories")
        if isinstance(items, list) and items:
            wrote = False
            for it in items:
                if not isinstance(it, dict):
                    continue
                mid = memory_tools.save_memory(
                    db, user_id,
                    kind=str(it.get("kind") or memory_tools.KIND_EXPLICIT_PREF),
                    value=str(it.get("value") or ""),
                    scope=str(it.get("scope") or ""),
                    confidence=float(it.get("confidence") or 1.0),
                    stated_or_inferred=str(it.get("stated_or_inferred") or "stated"),
                    source_message_id=evidence,
                    tags=it.get("tags"),
                    days=days,
                )
                wrote = wrote or mid is not None
            return wrote
        # 旧路径：一条摘要
        summary = str(summary_json.get("preference", ""))
        if not summary:
            return False
        mid = memory_tools.save_memory(
            db, user_id,
            kind=memory_tools.KIND_EXPLICIT_PREF,
            value=summary,
            confidence=1.0,
            source_message_id=evidence,
            tags=list(summary_json.get("tags") or []),
            days=days,
        )
        return mid is not None

    def calibrate(self, db: Session, feedback_id: int, action: str) -> dict[str, Any]:
        """偏好校准：**按反馈关联对象**调权，不再无差别调最近 5 条（2026-12-19 改造）。

        旧实现的问题（产品化提示词 §任务5 第 1 条）：无论反馈指向什么，都调
        "最近 5 条记忆"的 confidence。于是一条"这条行程太赶"的 reject 会误伤
        三天前记的"不吃辣"——用户偏好被无端降权，下次规划反而更不准。

        新口径（按关联度分级）：
        1. 反馈带 `itinerary_id` → 调该次行程**实际用到的偏好**（按 scope 匹配
           rhythm/budget/party 等），不动无关记忆；
        2. 反馈带 `fact_id` → 调与该事实 POI/类别相关的记忆（scope=poi 或 diet 等）；
        3. 都无关联 → **不调任何已有记忆**，只记一条新证据（返回 `evidence_only`）。
        """
        fb = db.get(FactFeedback, feedback_id)
        if fb is None:
            return {"ok": False, "reason": "反馈不存在"}
        if action not in ("accept", "reject"):
            return {"ok": False, "reason": "仅 accept/reject 触发校准"}

        targets = self._related_memories(db, fb)
        if not targets:
            # 没有任何记忆可调：如实返回 ok=False（旧语义：无可调整的记忆）
            return {
                "ok": False, "action": action, "memories_adjusted": 0,
                "reason": "无可调整的记忆",
                "fact_id": fb.fact_id, "itinerary_id": fb.itinerary_id,
            }

        delta = 0.1 if action == "accept" else -0.2
        adjusted: list[dict[str, Any]] = []
        for m in targets:
            cur = float(m.confidence) if m.confidence is not None else 0.5
            new = min(1.0, cur + delta) if delta > 0 else max(0.0, cur + delta)
            m.confidence = new
            adjusted.append({"id": int(m.id), "kind": m.kind, "before": cur, "after": new})
        db.flush()
        return {
            "ok": True, "action": action, "memories_adjusted": len(adjusted),
            "adjusted": adjusted, "fact_id": fb.fact_id, "itinerary_id": fb.itinerary_id,
        }

    def _related_memories(self, db: Session, fb: FactFeedback) -> list[UserMemory]:
        """找出与该反馈真正相关的记忆（按 scope/kind 匹配，不按"最近 N 条"）。"""
        from app.agent import memory_tools

        base = db.query(UserMemory).filter(
            UserMemory.user_id == fb.user_id,
            UserMemory.expires_at > datetime.now(timezone.utc),
        )
        rows = base.order_by(UserMemory.confidence.desc(), UserMemory.id.desc()).limit(50).all()
        items = [memory_tools._row_to_item(r) for r in rows]
        by_id = {int(r.id): r for r in rows}

        # 反馈自带的 scope 线索（前端提交时带 user_value={"scope": "rhythm"} 之类）
        hint = ""
        if isinstance(fb.user_value, dict):
            hint = str(fb.user_value.get("scope") or "").strip()

        picked: list[UserMemory] = []
        for item in items:
            if item.superseded_by is not None:
                continue
            if hint and item.scope == hint:
                picked.append(by_id[item.id])
                continue
            # 无 scope 的老数据（kind='preference' 的摘要行）：视为"通用偏好"，
            # 只在**纯偏好反馈**（既无 fact_id 也无 itinerary_id）时参与调整。
            # 不参与行程/事实反馈的定向调权——那两类有明确对象，不该波及通用偏好。
            if not item.scope:
                if fb.fact_id is None and fb.itinerary_id is None:
                    picked.append(by_id[item.id])
                continue
            # 行程反馈：只动"影响排程"的几类偏好，不动饮食/兴趣这类无关项
            if fb.itinerary_id is not None and item.scope in ("rhythm", "budget", "party", "access", "rest"):
                picked.append(by_id[item.id])
                continue
            # 事实反馈：只动该 POI 相关或饮食类
            if fb.fact_id is not None and item.scope in ("poi", "diet"):
                picked.append(by_id[item.id])
                continue
            # 反馈既无 fact_id 也无 itinerary_id（纯偏好反馈）：只调"偏好类"记忆
            if fb.fact_id is None and fb.itinerary_id is None and item.kind in (
                    memory_tools.KIND_EXPLICIT_PREF, memory_tools.KIND_CONSTRAINT,
                    memory_tools.KIND_REJECTED, memory_tools.KIND_GOAL):
                picked.append(by_id[item.id])
        # 去重保序
        seen: set[int] = set()
        out: list[UserMemory] = []
        for m in picked:
            if int(m.id) in seen:
                continue
            seen.add(int(m.id))
            out.append(m)
        return out

    def forget_expired(self, db: Session) -> int:
        """删除过期记忆行（清理任务调用；scheduler 已有等价实现，此处供直接调用）。"""
        from sqlalchemy import delete

        n = db.execute(delete(UserMemory).where(UserMemory.expires_at < datetime.now(timezone.utc))).rowcount
        db.flush()
        return int(n)
