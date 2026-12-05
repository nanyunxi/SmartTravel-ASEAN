"""LLM 适配层：渠道抽象、DeepSeek/LiteLLM 适配、注册表与 fallback。"""
from app.llm.adapter import ChatAdapter, LlmResponse, LlmUsage
from app.llm.deepseek import DeepSeekAdapter
from app.llm.litellm import LiteLlmAdapter
from app.llm.registry import LlmRegistry, get_llm_registry, reset_llm_registry

__all__ = [
    "ChatAdapter", "LlmResponse", "LlmUsage",
    "DeepSeekAdapter", "LiteLlmAdapter",
    "LlmRegistry", "get_llm_registry", "reset_llm_registry",
]
