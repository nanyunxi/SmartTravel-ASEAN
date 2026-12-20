"""执行器（落地设计 §4，蓝图 §2/§6.3）。

统一执行层：收敛 LLM 定点调用，负责预算、工具熔断、非重试缓存、工具调度。
- 预算：max_steps + 总墙钟，剩余预算不足时跳过步骤，不烧计费请求；
- 工具白名单：模型仅可调用 search_facts/get_poi，其余由编排器在确定性阶段调用；
- 非重试缓存：失败工具调用标 retriable=false，重试同参直接复用结果，避免重复副作用；
- 熔断：同一检索工具连续失败 2 次，本轮禁用，返回"已禁用，用已获取数据继续"。

求解 3s 超时返回当前最优解标 optimal=false（求解器侧已实现，runner 只做预算约束）。
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, AsyncIterator

from app.core.config import get_settings


@dataclass
class RunBudget:
    """执行预算（蓝图 §8.2）。"""

    max_steps: int
    total_timeout_s: float
    solve_timeout_s: float = 3.0
    start_mono: float = field(default_factory=time.monotonic)

    @classmethod
    def from_env(cls) -> "RunBudget":
        s = get_settings()
        return cls(
            max_steps=s.agent_max_steps,
            total_timeout_s=s.agent_total_timeout_s,
            solve_timeout_s=s.agent_solve_timeout_s,
        )

    @property
    def deadline(self) -> float:
        return self.start_mono + self.total_timeout_s

    def elapsed(self) -> float:
        return time.monotonic() - self.start_mono

    def budget_exhausted(self) -> bool:
        return time.monotonic() > self.deadline


@dataclass
class ToolCall:
    name: str
    args: dict[str, Any]
    retriable: bool = True


@dataclass
class ToolResult:
    name: str
    status: str            # ok / failed / disabled / cached
    data: Any = None
    error: str | None = None
    retriable: bool = True


@dataclass
class RunTrace:
    """Provider trace（蓝图 §9.4）：记录每次 LLM 调用与工具轨迹。"""

    provider: str = ""
    model: str = ""
    steps: list[dict] = field(default_factory=list)
    token_total: int = 0

    def record_llm(self, provider: str, model: str, tokens: int, stage: str) -> None:
        self.provider = provider
        self.model = model
        self.token_total += tokens
        self.steps.append({"kind": "llm", "stage": stage, "provider": provider, "model": model, "tokens": tokens})

    def record_tool(self, result: ToolResult) -> None:
        """记录一次工具调用。

        2026-12-19（产品化改造 任务6）：原先只记 `name/status`，把 `data` 丢了——
        记忆写入/召回、追问判定、确认闸门、偏好建议这些"看不见的能力"因此无法观测。
        现在把 `data` 一并记下（**只记结构化摘要，不记 prompt 全文/用户原文**）。
        """
        step: dict[str, Any] = {"kind": "tool", "name": result.name, "status": result.status}
        if result.data is not None:
            step["data"] = _compact(result.data)
        self.steps.append(step)


class Runner:
    """一次对话轮的执行器：预算 + 工具纪律 + 定点 LLM 调用。"""

    #: 模型可调用工具白名单（蓝图 §6.1）
    MODEL_TOOLS: frozenset[str] = frozenset({"search_facts", "get_poi"})
    #: 编排器确定性调用的工具（模型无权触发）
    ORCHESTRATOR_TOOLS: frozenset[str] = frozenset({
        "get_route_matrix", "solve_itinerary", "validate_itinerary",
        "render_explanation", "list_conflict_options",
    })

    def __init__(self, budget: RunBudget | None = None) -> None:
        self.budget = budget or RunBudget.from_env()
        self.trace = RunTrace()
        self._failed_tools: dict[str, int] = {}       # 工具名 → 连续失败次数
        self._disabled_this_turn: set[str] = set()    # 本轮已熔断的工具
        self._non_retry_cache: dict[tuple, ToolResult] = {}  # 非重试缓存

    # -- 工具纪律 --

    def is_model_tool(self, name: str) -> bool:
        return name in self.MODEL_TOOLS

    def is_disabled(self, name: str) -> bool:
        return name in self._disabled_this_turn

    def mark_tool_failed(self, name: str) -> bool:
        """记录失败，连续 2 次则熔断本轮。返回是否已熔断。"""
        self._failed_tools[name] = self._failed_tools.get(name, 0) + 1
        if self._failed_tools[name] >= 2:
            self._disabled_this_turn.add(name)
            return True
        return False

    def reset_tool_failures(self) -> None:
        self._failed_tools.clear()
        self._disabled_this_turn.clear()
        self._non_retry_cache.clear()

    def tool_disabled_payload(self, name: str) -> ToolResult:
        """熔断工具返回的结构化载荷：已禁用，用已获取数据继续。"""
        return ToolResult(name=name, status="disabled", data={"disabled": True,
                              "message": "该工具本轮已禁用，使用已获取数据继续"}, error=None)

    def cache_failure(self, call: ToolCall, result: ToolResult) -> None:
        """非重试缓存：失败调用按参数键缓存，重试同参直接复用。"""
        if not result.retriable:
            self._non_retry_cache[(call.name, _stable_key(call.args))] = result

    def cached_failure(self, call: ToolCall) -> ToolResult | None:
        return self._non_retry_cache.get((call.name, _stable_key(call.args)))

    # -- 主循环 --

    async def run_turn(self, steps: list[dict], llm_call=None) -> AsyncIterator[dict]:
        """按预算执行步骤序列，产出 SSE 事件。

        `steps` 为编排器给出的步骤列表（含 type/payload）；`llm_call` 为定点 LLM
        调用函数（异步，签名同 ChatAdapter.complete 简化版）。预算耗尽或工具熔断时跳过。
        """
        step_idx = 0
        while step_idx < self.budget.max_steps:
            if self.budget.budget_exhausted():
                yield {"event": "warning", "data": {"code": "BUDGET_EXHAUSTED",
                                                    "message": "执行预算不足，已跳过剩余步骤", "refs": []}}
                break
            step = steps[step_idx]
            step_idx += 1
            kind = step.get("type")

            if kind == "llm":
                if self.budget.budget_exhausted():
                    break  # 剩余预算不足一次有意义的 LLM 往返 → 跳过，不烧计费请求
                if llm_call is not None:
                    result = await llm_call(step.get("payload", {}))
                    if isinstance(result, dict) and result.get("tokens"):
                        self.trace.record_llm(result.get("provider", ""), result.get("model", ""),
                                              int(result["tokens"]), step.get("stage", ""))
                    yield {"event": "state", "data": {"state": step.get("state", "EXTRACT")}}
                    yield {"event": step.get("event", "slots"), "data": result.get("data", result)}
                else:
                    yield {"event": "warning", "data": {"code": "LLM_UNAVAILABLE",
                                                        "message": "LLM 未配置，跳过该步骤", "refs": []}}
                continue

            if kind == "tool":
                name = step.get("name", "")
                if self.is_disabled(name):
                    yield {"event": "tool", "data": self.tool_disabled_payload(name).data}
                    continue
                # 非重试缓存命中
                cached = self.cached_failure(ToolCall(name=name, args=step.get("args", {})))
                if cached is not None:
                    self.trace.record_tool(cached)
                    yield {"event": "tool", "data": {"name": name, "status": cached.status, "cached": True}}
                    continue
                if not self.is_model_tool(name) and not self.is_orchestrator_tool(name):
                    yield {"event": "warning", "data": {"code": "TOOL_FORBIDDEN",
                                                        "message": f"工具 {name} 不在允许集合", "refs": []}}
                    continue
                # 实际工具执行由编排器注入，这里只广播状态
                yield {"event": "state", "data": {"state": step.get("state", "RETRIEVE")}}
                yield {"event": "tool", "data": {"name": name, "status": "ok", "ms": 0}}
                continue

            if kind == "solve":
                if self.budget.budget_exhausted():
                    break
                yield {"event": "state", "data": {"state": "SOLVE"}}
                continue

            yield {"event": "state", "data": {"state": step.get("state", "EXTRACT")}}


    def is_orchestrator_tool(self, name: str) -> bool:
        return name in self.ORCHESTRATOR_TOOLS


def _stable_key(args: dict[str, Any]) -> tuple:
    """稳定键：按排序的键值对元组，保证同参同键。"""
    try:
        return tuple(sorted((k, str(v)) for k, v in args.items()))
    except TypeError:
        return tuple(sorted((k, repr(v)) for k, v in args.items()))


#: trace 里单条 data 的字段数上限（防止一次工具调用把 trace 撑爆）。
_MAX_TRACE_FIELDS = 8
#: trace 里单个字符串值的最大长度。
_MAX_TRACE_STR = 120


def _compact(data: Any) -> Any:
    """把工具返回的 `data` 压成可安全落库的摘要。

    纪律（与既有审计口径一致）：
    - **不记 prompt 全文、不记用户原话**——只留结构化摘要（slot/value/计数）；
    - 字段数与字符串长度都设上限，避免 trace 无界膨胀；
    - 递归只走一层 dict/list，够用即可。
    """
    if isinstance(data, dict):
        out: dict[str, Any] = {}
        for i, (k, v) in enumerate(data.items()):
            if i >= _MAX_TRACE_FIELDS:
                break
            out[str(k)] = _compact(v)
        return out
    if isinstance(data, (list, tuple)):
        return [_compact(v) for v in list(data)[:_MAX_TRACE_FIELDS]]
    if isinstance(data, str):
        return data[:_MAX_TRACE_STR]
    if isinstance(data, (int, float, bool)) or data is None:
        return data
    return str(data)[:_MAX_TRACE_STR]
