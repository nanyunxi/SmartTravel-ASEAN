"""LLM 渠道注册表（蓝图 §1.1 / 落地设计 §14）。

按环境变量组装 fallback 链：
- 默认：仅 DeepSeek 单渠道（复用既有 `integrations/deepseek.py`），不破坏现状；
- 配置多渠道（`LLM_1_*` 等）时：DeepSeek → LiteLLM 依次回退。

所有渠道均未配置/不可用时，`complete` 抛 `LLM_UNAVAILABLE`，编排器走规则兜底。
"""
from __future__ import annotations

import logging
from typing import Iterable

from app.core.config import get_settings
from app.llm.adapter import ChatAdapter, LlmResponse
from app.llm.deepseek import DeepSeekAdapter

logger = logging.getLogger("zhiyou.llm.registry")


def _build_chain() -> list[ChatAdapter]:
    """根据配置构建渠道链（按优先级）。"""
    chain: list[ChatAdapter] = [DeepSeekAdapter()]
    s = get_settings()

    # 可选 LiteLLM 多渠道（蓝图 §13.1：LLM_1_* 等）
    llm1_provider = s.__dict__.get("llm1_provider") if hasattr(s, "llm1_provider") else None
    litellm_model = s.__dict__.get("litellm_model") if hasattr(s, "litellm_model") else None
    if litellm_model:
        try:
            from app.llm.litellm import LiteLlmAdapter

            chain.append(LiteLlmAdapter(litellm_model))
        except Exception as exc:  # litellm 未安装等
            logger.warning("litellm adapter unavailable, skip", extra={"extra_fields": {"err": str(exc)}})
    return chain


class LlmRegistry:
    """持有渠道链，提供带 fallback 的 `complete`。"""

    _chain: list[ChatAdapter] | None = None

    def __init__(self, chain: Iterable[ChatAdapter] | None = None) -> None:
        self._chain = list(chain) if chain is not None else _build_chain()

    @classmethod
    def reset(cls) -> None:
        cls._chain = None

    def get_chain(self) -> list[ChatAdapter]:
        if self._chain is None:
            self._chain = _build_chain()
        return self._chain

    async def complete(
        self,
        messages: list[dict],
        *,
        json_mode: bool = False,
        temperature: float = 0.2,
        max_tokens: int = 1024,
    ) -> LlmResponse:
        last_exc: Exception | None = None
        for adapter in self.get_chain():
            try:
                return await adapter.complete(
                    messages, json_mode=json_mode, temperature=temperature, max_tokens=max_tokens,
                )
            except Exception as exc:
                last_exc = exc
                logger.warning(
                    "llm channel failed, trying fallback",
                    extra={"extra_fields": {"channel": adapter.name, "err": str(exc)}},
                )
        raise RuntimeError(f"LLM_UNAVAILABLE: {last_exc}") from last_exc


_registry: LlmRegistry | None = None


def get_llm_registry() -> LlmRegistry:
    global _registry
    if _registry is None:
        _registry = LlmRegistry()
    return _registry


def reset_llm_registry() -> None:
    """测试用：重建注册表。"""
    global _registry
    _registry = None
    LlmRegistry.reset()


_ = get_settings
