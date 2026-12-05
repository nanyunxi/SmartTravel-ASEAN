"""智能体结构化输出契约（设计文档 §5.5 / §5.7）。

编排器对 DeepSeek 只允许两种输出：
1. **抽取**：`{intent, slots, missing[], detected_locale, ask}`
2. **解释**：`{template_key, slots{}, citation_ids[]}`——只选模板与填槽，不允许自由文本。

Pydantic 校验失败即重试（§5.7）；连续失败走规则抽取兜底。
"""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from app.schemas.slots import SlotsIn

Intent = Literal["generate", "replan", "ask", "chat"]


class AskOption(BaseModel):
    label_key: str
    value: Any


class AskOut(BaseModel):
    slot: str
    question_key: str
    options: list[AskOption] = Field(default_factory=list)


class ExtractOut(BaseModel):
    """抽取阶段结构化输出。"""

    intent: Intent = "generate"
    slots: SlotsIn
    missing: list[str] = Field(default_factory=list)
    detected_locale: str = "vi-VN"
    ask: AskOut | None = None


class ExplainOut(BaseModel):
    """解释阶段结构化输出：只选模板 + 填槽，数字由服务端注入。"""

    template_key: str
    slots: dict[str, Any] = Field(default_factory=dict)
    citation_ids: list[int] = Field(default_factory=list)


class ConflictOptionOut(BaseModel):
    key: Literal["less", "more"]
    title_key: str
    desc_key: str
    stats: dict[str, Any] = Field(default_factory=dict)
    plan: dict[str, Any] = Field(default_factory=dict)
    itinerary_id: int | None = None


EXTRACT_PROMPT = (
    "你是行程需求抽取器。从用户消息中抽取结构化槽位，只输出 JSON。\n"
    "槽位字段：days, origin, party{adults,elders,children}, budget_cny, diet[], interests[], "
    "rhythm, must_visit[], locale, start_date, start_time, opt_in[]。\n"
    "规则：\n"
    "- 不产出任何数字以外的推断；识别不到的字段保持缺省。\n"
    "- origin 必须用户明确给出，禁止默认值。\n"
    "- missing 列出仍缺失的关键槽位（days/origin/party 之一）。\n"
    "- 只输出 JSON，不要解释。"
)

EXPLAIN_PROMPT = (
    "你是行程解释器。给定可用模板键与槽位，只选择 template_key 并填槽，输出 JSON。\n"
    "禁止自由文本，禁止生成任何数字；数字由服务端注入。\n"
    "只输出 JSON。"
)

# 完整系统提示词按阶段从 .txt 文件加载（落地设计 §12），与上方的结构化指令分离。
from app.agent.prompts import loader  # noqa: E402

SYSTEM_PROMPT_EXTRACT = loader.EXTRACT_PROMPT()
SYSTEM_PROMPT_EXPLAIN = loader.EXPLAIN_PROMPT()
SYSTEM_PROMPT_CONFLICT = loader.CONFLICT_PROMPT()
