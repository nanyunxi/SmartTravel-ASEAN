"""LLM 适配层抽象（设计文档 §1.1 / 落地设计 §14）。

智能体编排器只依赖 `ChatAdapter.complete()`，不直接耦合具体渠道。
- 默认走 DeepSeek 单渠道（复用 `app/integrations/deepseek.py`），不破坏既有行为；
- 配置多渠道时由 `registry` 组成 fallback 链。
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass


@dataclass
class LlmUsage:
    """单次调用的 token 计量（供 provider trace 与匿名预算核对）。"""

    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0


@dataclass
class LlmResponse:
    text: str
    usage: LlmUsage
    provider: str
    model: str


class ChatAdapter(ABC):
    """渠道抽象：编排器的定点 LLM 调用唯一入口。"""

    #: 渠道标识，写入 provider trace
    name: str = "base"

    @abstractmethod
    async def complete(
        self,
        messages: list[dict],
        *,
        json_mode: bool = False,
        temperature: float = 0.2,
        max_tokens: int = 1024,
    ) -> LlmResponse:
        """返回模型文本与用量。失败抛异常，由调用方/registry 决定兜底。"""

    def close(self) -> None:  # 可选的连接资源释放
        pass
