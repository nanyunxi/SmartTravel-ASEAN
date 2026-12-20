"""写操作确认闸门（产品化改造 任务4）。

原则（产品化提示词 §任务4）
--------------------------
**任何会改变用户行程的写操作，执行前必须让用户过目**：
- 排程生成：先出需求确认卡，用户点「就按这个生成」才落库；
- 对话式重排 / 改天数 / 换站点：先出 **diff 卡**（改了什么、影响哪天、预算变化），
  确认后才写；未确认不覆盖原行程。

设计要点
--------
- **复用现有 `ask` 事件承载**（不新增 SSE 事件名，遵守 11 种事件契约）：
  diff 卡就是一个 `ask` 事件，`slot="confirm_replan"`，`options` 里带
  `{"__confirm_replan__": token}` / `{"__cancel_replan__": token}`；
- **pending 暂存**：未确认的变更暂存在 `Conversation.slots["_pending_replan"]`
  （与既有 `_confirmed` / `_awaiting_ask` 同一种保留键风格），确认时取出执行、
  取消时丢弃；
- **token 防串**：每次预览生成一次性 token，确认时必须匹配，避免用户点了旧卡
  却执行了新变更。
"""
from __future__ import annotations

import hashlib
import json
import logging
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger("zhiyou.agent.confirm_gate")

#: 保留键：暂存的待确认变更（与会话 slots 一起持久化）。
PENDING_KEY = "_pending_replan"

#: 确认卡的类型标记（`ask` 事件的 slot）。
CONFIRM_REPLAN_SLOT = "confirm_replan"

#: 选项值里的标记键。
CONFIRM_FLAG = "__confirm_replan__"
CANCEL_FLAG = "__cancel_replan__"

#: 暂存有效期（秒）：超过则视为过期，确认时拒绝（防止用户隔天点旧卡）。
PENDING_TTL_S = 30 * 60

#: 变更类型 → 中文说明（diff 卡用）。
_CHANGE_LABELS: dict[str, str] = {
    "add_poi": "加一个点",
    "remove_poi": "去掉一个点",
    "swap_poi": "换一个点",
    "move_day": "换个天",
    "change_days": "改天数",
    "change_budget": "改预算",
    "lock": "锁定",
    "unlock": "解锁",
}


@dataclass
class PendingChange:
    """一次待确认的写操作。"""

    token: str
    change: dict[str, Any]
    day_index: int
    created_at: float
    #: 预览出的 diff 摘要（给用户看）
    summary: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {"token": self.token, "change": self.change,
                "day_index": self.day_index, "created_at": self.created_at,
                "summary": self.summary}

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "PendingChange | None":
        try:
            return cls(
                token=str(raw["token"]), change=dict(raw.get("change") or {}),
                day_index=int(raw.get("day_index") or 1),
                created_at=float(raw.get("created_at") or 0),
                summary=dict(raw.get("summary") or {}),
            )
        except (KeyError, TypeError, ValueError):
            return None


def new_token() -> str:
    """一次性 token（短、可放 URL/按钮值）。"""
    return uuid.uuid4().hex[:12]


def is_expired(pending: PendingChange, *, now: float | None = None) -> bool:
    ts = time.time() if now is None else now
    return (ts - pending.created_at) > PENDING_TTL_S


def plan_fingerprint(plan: dict) -> str:
    """行程指纹：用于判断"用户看到的就是要改的那份"。"""
    try:
        raw = json.dumps(plan or {}, ensure_ascii=False, sort_keys=True, default=str)
    except (TypeError, ValueError):
        raw = str(plan)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def build_diff(before: dict, after: dict) -> dict[str, Any]:
    """对比前后两份 plan，产出人可读的 diff 摘要。

    只报**用户关心的**：哪天变了、站点增减、预算变化。不做逐字段 diff
    （用户看不懂 `travel.minutes` 从 12 变 14）。
    """
    diff: dict[str, Any] = {"days": [], "budget_delta": None,
                            "stops_added": [], "stops_removed": [], "affected_days": []}

    def day_map(plan: dict) -> dict[int, dict]:
        out: dict[int, dict] = {}
        for d in (plan or {}).get("days") or []:
            try:
                out[int(d.get("day_index") or 0)] = d
            except (TypeError, ValueError):
                continue
        return out

    b, a = day_map(before), day_map(after)
    all_days = sorted(set(b) | set(a))
    for idx in all_days:
        bd, ad = b.get(idx) or {}, a.get(idx) or {}
        b_stops = {int(s.get("poi_id") or 0) for s in (bd.get("stops") or [])
                   if s.get("category") not in ("meal",)}
        a_stops = {int(s.get("poi_id") or 0) for s in (ad.get("stops") or [])
                   if s.get("category") not in ("meal",)}
        added = a_stops - b_stops
        removed = b_stops - a_stops
        if added or removed or bd.get("end_time") != ad.get("end_time"):
            diff["affected_days"].append(idx)
            entry: dict[str, Any] = {"day_index": idx, "added": sorted(added),
                                     "removed": sorted(removed)}
            if bd.get("end_time") != ad.get("end_time"):
                entry["end_time"] = {"before": bd.get("end_time"), "after": ad.get("end_time")}
            diff["days"].append(entry)
        for pid in added:
            name = next((s.get("name_zh") for s in (ad.get("stops") or [])
                         if int(s.get("poi_id") or 0) == pid), str(pid))
            diff["stops_added"].append({"day": idx, "poi_id": pid, "name": name})
        for pid in removed:
            name = next((s.get("name_zh") for s in (bd.get("stops") or [])
                         if int(s.get("poi_id") or 0) == pid), str(pid))
            diff["stops_removed"].append({"day": idx, "poi_id": pid, "name": name})

    def total_cost(plan: dict) -> float:
        return sum(float(d.get("cost_cny") or 0) for d in (plan or {}).get("days") or [])

    try:
        diff["budget_delta"] = round(total_cost(after) - total_cost(before), 2)
    except (TypeError, ValueError):
        diff["budget_delta"] = None
    diff["has_changes"] = bool(diff["days"] or diff["stops_added"] or diff["stops_removed"])
    return diff


def describe_change(change: dict[str, Any]) -> str:
    """一句话说明这次写操作要做什么（diff 卡标题用）。"""
    ctype = str((change or {}).get("type") or "")
    label = _CHANGE_LABELS.get(ctype, ctype or "调整")
    target = change.get("poi_id") or change.get("replacement_poi_id")
    if target and ctype in ("add_poi", "remove_poi", "swap_poi"):
        return f"{label}（poi {target}）"
    if ctype == "change_days" and change.get("days"):
        return f"{label} → {change['days']} 天"
    return label


def build_confirm_payload(pending: PendingChange, *, locale: str = "zh-CN") -> dict[str, Any]:
    """构造确认卡的 `ask` 事件 payload（复用既有事件，不新增类型）。

    `options` 里两个按钮分别带确认/取消标记与 token——用户点哪个都带 token，
    避免"点了旧卡却执行新变更"。
    """
    summary = pending.summary or {}
    diff = summary.get("diff") or {}
    lines: list[str] = [describe_change(pending.change)]
    for item in (diff.get("stops_added") or [])[:5]:
        lines.append(f"+ 第{item.get('day')}天 {item.get('name')}")
    for item in (diff.get("stops_removed") or [])[:5]:
        lines.append(f"- 第{item.get('day')}天 {item.get('name')}")
    delta = diff.get("budget_delta")
    if isinstance(delta, (int, float)) and abs(delta) >= 0.01:
        sign = "+" if delta > 0 else ""
        lines.append(f"预算变化：{sign}{delta:.0f} 元")
    affected = diff.get("affected_days") or []
    if affected:
        lines.append("影响第 " + "、".join(str(d) for d in affected) + " 天")

    return {
        "slot": CONFIRM_REPLAN_SLOT,
        "question_key": "ask.confirmReplan",
        "options": [
            {"label_key": "ask.confirmReplan.opt.apply", "value": {CONFIRM_FLAG: pending.token}},
            {"label_key": "ask.confirmReplan.opt.cancel", "value": {CANCEL_FLAG: pending.token}},
        ],
        # 摘要随事件下发，前端可渲染成 diff 卡（不改事件名，只加字段）
        "summary": {"preview": "\n".join(lines), "diff": diff,
                    "token": pending.token},
    }


def save_pending(conv: Any, pending: PendingChange) -> None:
    """把待确认变更写进会话保留键（随 slots 一起持久化）。"""
    raw = dict(getattr(conv, "slots", None) or {})
    raw[PENDING_KEY] = pending.as_dict()
    conv.slots = raw


def load_pending(conv: Any) -> PendingChange | None:
    raw = getattr(conv, "slots", None)
    if not isinstance(raw, dict):
        return None
    data = raw.get(PENDING_KEY)
    if not isinstance(data, dict):
        return None
    return PendingChange.from_dict(data)


def clear_pending(conv: Any) -> None:
    raw = dict(getattr(conv, "slots", None) or {})
    if PENDING_KEY in raw:
        raw.pop(PENDING_KEY, None)
        conv.slots = raw


def resolve_choice(choice: dict[str, Any], conv: Any) -> tuple[str, PendingChange | None]:
    """解析用户对确认卡的选择。

    Returns:
        `(action, pending)`，action ∈ `confirm` / `cancel` / `mismatch` / `expired` / `none`。
        - `mismatch`：token 与暂存的不一致（用户点了旧卡）；
        - `expired`：暂存已过期；
        - `none`：不是确认卡的选择，交给其他分支处理。
    """
    value = (choice or {}).get("value")
    if not isinstance(value, dict):
        return "none", None
    token = value.get(CONFIRM_FLAG) or value.get(CANCEL_FLAG)
    if not token:
        return "none", None
    pending = load_pending(conv)
    if pending is None:
        return "expired", None
    if pending.token != str(token):
        logger.info("confirm_token_mismatch",
                    extra={"extra_fields": {"want": pending.token, "got": token}})
        return "mismatch", pending
    if is_expired(pending):
        return "expired", pending
    action = "confirm" if CONFIRM_FLAG in value else "cancel"
    return action, pending
