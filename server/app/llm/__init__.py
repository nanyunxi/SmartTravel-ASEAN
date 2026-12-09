"""LLM 统一出口（pydantic-ai 1.x）。

原手写四件套（adapter / registry / deepseek / litellm）已删除，
统一由 `app.llm.agent` 提供：extract_agent（结构化抽取）、complete（自由文本）、
LlmGate（并发信号量 + 熔断）、多渠道 fallback。
"""
from app.llm.agent import (
    LlmGate,
    Usage,
    complete,
    get_extract_agent,
    get_gate,
    reset_extract_agent,
    reset_gate,
)

__all__ = [
    "LlmGate", "Usage", "complete",
    "get_extract_agent", "reset_extract_agent",
    "get_gate", "reset_gate",
]
