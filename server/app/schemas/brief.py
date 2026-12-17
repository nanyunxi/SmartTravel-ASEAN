"""对话层 → 规划层的唯一交接物 `PlanningBrief`（重构提示词 §4.1）。

设计要点：
- **包裹而非修改 `SlotsIn`**：既有槽位契约（前端 `web/src/api/types.ts`、OpenAPI、
  数据库 `conversation.slots`）原样复用，不增删字段、不改默认值语义；
- 对话状态只有一份，全部由主对话 Agent 维护，规划服务拿到 Brief 后是**一次纯函数调用**；
- `ready` 与 `unresolved` 是交接门槛：`origin` 无默认值，必须用户确认后才能置 `ready=True`
  并进入求解（铁律 1 / 红线 1）。
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.slots import Locale, SlotsIn

#: 对话意图（与 IntentRouter 的五类对齐，收敛为规划层的四种交接语义）。
Intent = Literal["new", "modify", "qa", "chitchat"]


class PlanningBrief(BaseModel):
    """主对话 Agent 交给确定性规划服务的唯一结构化输入。

    ``slots`` 复用既有契约；本模型只增加"对话层上下文"，不改变槽位本身。
    """

    slots: SlotsIn = Field(default_factory=SlotsIn)
    intent: Intent = "new"
    #: 用户中途纠正记录（"不是3天，改2天"），供审计与回放。
    corrections: list[str] = Field(default_factory=list)
    #: 仍缺失的必填槽位；``origin`` 必须在此为空（即已确认）才能交接求解。
    unresolved: list[str] = Field(default_factory=list)
    language: Locale = "vi-VN"
    #: 每个字段来源：user / tool / default，便于审计（铁律 2 的可追溯性）。
    source_of: dict[str, str] = Field(default_factory=dict)
    #: 仅当必填槽位齐备且用户确认后为 True。
    ready: bool = False

    # -- 便捷判定 --

    @property
    def origin_confirmed(self) -> bool:
        return self.slots.origin is not None

    def missing_required(self) -> list[str]:
        """仍缺失的必填槽位（当前只有 ``origin`` 是无默认值必填项）。"""
        missing: list[str] = []
        if self.slots.origin is None:
            missing.append("origin")
        return missing

    def is_ready(self) -> bool:
        """必填槽位齐备才算可交接（``ready`` 由 Agent 在用户确认后显式置位）。"""
        return self.ready and not self.missing_required()

    def with_slots(self, slots: SlotsIn, **updates: object) -> "PlanningBrief":
        """返回一份更新了槽位的新 Brief（不改动原对象，便于图状态不可变传递）。"""
        data = self.model_dump()
        data["slots"] = slots.model_dump()
        data.update(updates)
        return PlanningBrief.model_validate(data)
