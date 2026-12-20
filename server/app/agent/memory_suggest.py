"""偏好建议生成：把累计反馈证据整理成可采纳的建议（产品化改造 任务5 第 2 条）。

对应参考案例里的「把证据整理成关系建议」：
> 不只记录反馈，而是从累计信号里推断出"你更偏好什么"，主动给一句建议，
> 用户确认后才写进记忆。

触发条件（产品化提示词 §任务5 第 2 条）
--------------------------------------
**累计证据**才建议，单次反馈不建议：
- 连续 2 次否决紧凑行程 → 建议「下次默认慢节奏」；
- 连续 2 次选择慢节奏 → 同上；
- 连续 2 次因预算被否 → 建议「设一个预算上限」。

纪律
----
- **不自动写记忆**：建议必须用户点「采纳」才落库（`save_memory`）；
- **不改台账事实**：反馈只调偏好置信度与生成建议（§任务5 第 3 条）；
- 建议最多 1 条，避免一次抛一堆让用户烦。
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.agent import memory_tools
from app.models import FactFeedback

logger = logging.getLogger("zhiyou.agent.memory_suggest")

#: 触发建议所需的最小证据条数（累计）。
MIN_EVIDENCE = 2

#: 证据回溯窗口（天）。
EVIDENCE_WINDOW_DAYS = 30

#: 建议类型 → (kind, scope, value, 建议文案 key)
SUGGESTIONS: dict[str, tuple[str, str, str, str]] = {
    "prefer_relaxed": (
        memory_tools.KIND_EXPLICIT_PREF, "rhythm", "偏好慢节奏",
        "suggest.prefer_relaxed",
    ),
    "prefer_intensive": (
        memory_tools.KIND_EXPLICIT_PREF, "rhythm", "偏好紧凑",
        "suggest.prefer_intensive",
    ),
    "budget_sensitive": (
        memory_tools.KIND_CONSTRAINT, "budget", "预算敏感，需要设上限",
        "suggest.budget_sensitive",
    ),
    "avoid_crowded": (
        memory_tools.KIND_REJECTED, "poi", "否决过人多拥挤的点",
        "suggest.avoid_crowded",
    ),
}


@dataclass
class Suggestion:
    """一条待用户采纳的偏好建议。"""

    kind: str
    scope: str
    value: str
    reason_key: str
    evidence_count: int

    def as_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind, "scope": self.scope, "value": self.value,
            "reason_key": self.reason_key, "evidence_count": self.evidence_count,
            "adoptable": True,
        }

    def as_ask_payload(self) -> dict[str, Any]:
        """渲染成 `ask` 事件（复用既有事件名，不新增类型）。"""
        return {
            "slot": "confirm_memory",
            "question_key": self.reason_key,
            "options": [
                {"label_key": "suggest.opt.adopt", "value": {"__adopt_memory__": self.value}},
                {"label_key": "suggest.opt.ignore", "value": {"__ignore_memory__": self.value}},
            ],
            "summary": {"suggestion": self.as_dict()},
        }


#: 反馈 kind → 倾向的建议类型（确定性映射，不做语义猜测）。
_KIND_TO_SUGGESTION: dict[str, str] = {
    "too_packed": "prefer_relaxed",
    "too_tired": "prefer_relaxed",
    "too_expensive": "budget_sensitive",
    "too_crowded": "avoid_crowded",
    "too_loose": "prefer_intensive",
}


def _recent_feedback(db: Session, user_id: int, *, days: int = EVIDENCE_WINDOW_DAYS) -> list[FactFeedback]:
    since = datetime.now(timezone.utc) - timedelta(days=days)
    try:
        return (
            db.query(FactFeedback)
            .filter(FactFeedback.user_id == user_id, FactFeedback.created_at >= since)
            .order_by(FactFeedback.id.desc())
            .limit(50)
            .all()
        )
    except Exception as exc:  # 表/字段缺失时不影响主链
        logger.warning("feedback_query_failed", extra={"extra_fields": {"err": str(exc)}})
        return []


def _has_memory(db: Session, user_id: int, scope: str, value: str) -> bool:
    """该建议是否已经在记忆里（避免重复建议同一件事）。"""
    try:
        items = memory_tools.recall_memories(db, user_id, scope=scope, limit=10)
    except Exception:
        return False
    return any(i.value == value for i in items)


def suggest_preference(
    db: Session,
    user_id: int | None,
    *,
    min_evidence: int = MIN_EVIDENCE,
) -> Suggestion | None:
    """根据累计反馈生成**一条**偏好建议（没有足够证据返回 None）。

    判定逻辑（确定性，不调 LLM）：
    1. 取近 30 天反馈，按 `kind` 归并计数；
    2. 达到 `min_evidence` 条且映射到某建议类型 → 候选；
    3. 该建议若已在记忆里，跳过（不重复问）；
    4. 多个候选时取证据最多的一个。
    """
    if user_id is None:
        return None
    rows = _recent_feedback(db, int(user_id))
    if not rows:
        return None

    counts: dict[str, int] = {}
    for fb in rows:
        key = _KIND_TO_SUGGESTION.get(str(fb.kind or ""))
        if key:
            counts[key] = counts.get(key, 0) + 1

    candidates = [(k, n) for k, n in counts.items() if n >= min_evidence]
    if not candidates:
        return None
    candidates.sort(key=lambda kv: -kv[1])

    for key, n in candidates:
        kind, scope, value, reason_key = SUGGESTIONS[key]
        if _has_memory(db, int(user_id), scope, value):
            continue  # 已经在记忆里，不必再建议
        return Suggestion(kind=kind, scope=scope, value=value,
                          reason_key=reason_key, evidence_count=n)
    return None


def adopt_suggestion(
    db: Session,
    user_id: int | None,
    suggestion: Suggestion,
    *,
    source_message_id: int | None = None,
) -> int | None:
    """用户采纳建议 → 写入记忆（这是**唯一**写记忆的路径，不由系统自动写）。"""
    if user_id is None:
        return None
    mid = memory_tools.save_memory(
        db, int(user_id),
        kind=suggestion.kind, value=suggestion.value, scope=suggestion.scope,
        confidence=1.0, stated_or_inferred="stated",
        source_message_id=source_message_id,
        tags=[suggestion.scope],
    )
    if mid is not None:
        logger.info("memory_suggestion_adopted",
                    extra={"extra_fields": {"id": mid, "value": suggestion.value}})
    return mid


def parse_suggestion_from_choice(choice: dict[str, Any]) -> tuple[str, str]:
    """解析用户对建议卡的选择。

    Returns:
        `(action, value)`，action ∈ `adopt` / `ignore` / `none`。
    """
    value = (choice or {}).get("value")
    if not isinstance(value, dict):
        return "none", ""
    if "__adopt_memory__" in value:
        return "adopt", str(value["__adopt_memory__"])
    if "__ignore_memory__" in value:
        return "ignore", str(value["__ignore_memory__"])
    return "none", ""


def suggestion_by_value(value: str) -> Suggestion | None:
    """按 value 反查建议定义（确认时用，避免前端传回伪造的 kind/scope）。"""
    for _key, (kind, scope, val, reason_key) in SUGGESTIONS.items():
        if val == value:
            return Suggestion(kind=kind, scope=scope, value=val,
                              reason_key=reason_key, evidence_count=0)
    return None


def dump_suggestion(s: Suggestion) -> str:
    return json.dumps(s.as_dict(), ensure_ascii=False)


def load_suggestion(raw: str | dict[str, Any]) -> Suggestion | None:
    try:
        data = json.loads(raw) if isinstance(raw, str) else dict(raw)
    except (json.JSONDecodeError, TypeError, ValueError):
        return None
    try:
        return Suggestion(
            kind=str(data["kind"]), scope=str(data.get("scope") or ""),
            value=str(data["value"]), reason_key=str(data.get("reason_key") or ""),
            evidence_count=int(data.get("evidence_count") or 0),
        )
    except (KeyError, TypeError, ValueError):
        return None
