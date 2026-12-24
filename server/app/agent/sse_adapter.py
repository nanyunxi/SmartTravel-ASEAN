"""SSE 适配层（重构提示词 §4.4 / Stage 3）。

把主对话 Agent 与工具事件翻译成**既有 11 种 SSE 事件**，前端零改动：

    state / slots / ask / locale / tool / plan / conflict / explain_delta / warning / done / error

职责边界：
- **只翻译，不改变语义**：事件名与 payload 字段结构逐字保持现有定义（见
  `web/src/api/types.ts` 的 `SseEvent`）；本层是"契约守门人"，任何内部事件
  都必须收敛到这 11 种，非法事件名直接拒绝；
- **终态纪律**：`ask` / `conflict` 后必须紧跟 `done{awaiting_user:true}`；
  一轮的最后一个事件必须是 `done`（或异常时的 `error` + `done`）；
- **payload 归一**：缺省字段按契约补默认值，多余字段裁剪，保证前端类型安全。

本层不产生任何业务数字——数字全部来自工具/规划服务，适配层只做搬运。
"""
from __future__ import annotations

import logging
from typing import Any, AsyncIterator

logger = logging.getLogger("zhiyou.agent.sse_adapter")

#: 固定 11 种事件（重构提示词 §1.2 / §4.4，前端按 `event` 字段分发）。
SSE_EVENTS: frozenset[str] = frozenset({
    "state", "slots", "ask", "locale", "tool", "plan",
    "conflict", "explain_delta", "warning", "done", "error",
})


def is_contract_event(name: str) -> bool:
    return name in SSE_EVENTS


def _require_contract(name: str) -> None:
    if name not in SSE_EVENTS:
        raise ValueError(f"非契约事件：{name!r}（允许：{sorted(SSE_EVENTS)}）")


# ---------------- 事件构造器（契约字段逐字对齐） ----------------

def state_ev(state: str) -> dict:
    return {"event": "state", "data": {"state": state}}


def slots_ev(slots: dict, *, missing: list[str] | None = None,
             assumed: list[str] | None = None) -> dict:
    return {
        "event": "slots",
        "data": {"slots": slots, "missing": list(missing or []), "assumed": list(assumed or [])},
    }


def ask_ev(slot: str, question_key: str, options: list[dict], **extra: Any) -> dict:
    data: dict[str, Any] = {"slot": slot, "question_key": question_key, "options": list(options)}
    data.update(extra)
    return {"event": "ask", "data": data}


def locale_ev(detected: str, declared: str, action: str) -> dict:
    return {"event": "locale", "data": {"detected": detected, "declared": declared, "action": action}}


def tool_ev(name: str, status: str, *, ms: int = 0, count: int | None = None,
            code: str | None = None) -> dict:
    data: dict[str, Any] = {"name": name, "status": status, "ms": ms}
    if count is not None:
        data["count"] = count
    if code is not None:
        data["code"] = code
    return {"event": "tool", "data": data}


def plan_ev(itinerary_id: int | None, plan: dict, **extra: Any) -> dict:
    data: dict[str, Any] = {"itinerary_id": itinerary_id, "plan": plan}
    data.update(extra)
    return {"event": "plan", "data": data}


def conflict_ev(options: list[dict], reason_key: str) -> dict:
    return {"event": "conflict", "data": {"options": list(options), "reason_key": reason_key}}


def explain_delta_ev(text: str, *, purpose: str | None = None) -> dict:
    """explain_delta 事件。`purpose` 为可选扩展字段（不新增事件名）：
    'explain'=行程解释（前端显示标题），'qa'/'chat'=问答/闲聊（不显示标题）。
    缺省不下发该字段，前端按"无标题"处理，保证旧调用方兼容。
    """
    data: dict[str, Any] = {"text": text}
    if purpose is not None:
        data["purpose"] = purpose
    return {"event": "explain_delta", "data": data}


def warning_ev(code: str, message: str, refs: list[str] | None = None) -> dict:
    return {"event": "warning", "data": {"code": code, "message": message, "refs": list(refs or [])}}


def done_ev(*, message_id: int = 0, latency_ms: int = 0, awaiting_user: bool = False,
            await_key: str | None = None, settled: str | None = None,
            clarification: bool | None = None, clarification_key: str | None = None,
            clarification_params: dict[str, str] | None = None,
            answer_source: str | None = None, cache_hit: bool | None = None) -> dict:
    data: dict[str, Any] = {
        "message_id": message_id, "latency_ms": latency_ms, "awaiting_user": awaiting_user,
    }
    if await_key is not None:
        data["await"] = await_key
    if settled is not None:
        data["settled"] = settled
    if clarification is not None:
        data["clarification"] = clarification
    if clarification_key is not None:
        data["clarification_key"] = clarification_key
    if clarification_params is not None:
        data["clarification_params"] = clarification_params
    if answer_source is not None:
        data["answer_source"] = answer_source
    if cache_hit is not None:
        data["cache_hit"] = cache_hit
    return {"event": "done", "data": data}


def error_ev(code: str, message: str) -> dict:
    return {"event": "error", "data": {"code": code, "message": message}}


# ---------------- 归一化 ----------------

def normalize(ev: dict) -> dict:
    """把一个内部事件收敛成契约事件；非法事件名抛错。"""
    if not isinstance(ev, dict) or "event" not in ev:
        raise ValueError("事件必须是含 event 字段的 dict")
    name = str(ev["event"])
    _require_contract(name)
    data = ev.get("data")
    if not isinstance(data, dict):
        data = {}
    return {"event": name, "data": data}


async def adapt_stream(events: AsyncIterator[dict]) -> AsyncIterator[dict]:
    """把 Agent 内部事件流翻译成契约事件流。

    不改变事件顺序；仅做校验与归一，保证输出事件名恒在 11 种之内、payload 为 dict。
    """
    async for ev in events:
        try:
            yield normalize(ev)
        except ValueError as exc:
            logger.warning("sse_adapter_rejected", extra={"extra_fields": {"err": str(exc)}})
            yield error_ev("INTERNAL", "内部事件不合法，已忽略")


def event_names(events: list[dict]) -> list[str]:
    """提取事件名序列（测试/审计用）。"""
    return [str(e.get("event")) for e in events if isinstance(e, dict)]
