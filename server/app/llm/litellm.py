"""LiteLLM 渠道适配（可选，蓝图 §1.1 多渠道回退）。

仅在配置了多渠道（`LLM_1_*`）且安装了 `litellm` 时启用；未安装时
`registry` 自动回退到 DeepSeek 单渠道，不破坏既有行为。
"""
from __future__ import annotations

from app.llm.adapter import ChatAdapter, LlmResponse, LlmUsage


class LiteLlmAdapter(ChatAdapter):
    name = "litellm"

    def __init__(self, model: str) -> None:
        self.model = model

    async def complete(
        self,
        messages: list[dict],
        *,
        json_mode: bool = False,
        temperature: float = 0.2,
        max_tokens: int = 1024,
    ) -> LlmResponse:
        import litellm  # 延迟导入，未安装时由 registry 兜底

        extra: dict = {"max_tokens": max_tokens, "temperature": temperature}
        if json_mode:
            extra["response_format"] = {"type": "json_object"}
        res = await litellm.acompletion(model=self.model, messages=messages, **extra)
        text = str(res.choices[0].message.content or "")
        usage_obj = getattr(res, "usage", None)
        if usage_obj is not None:
            usage = LlmUsage(
                prompt_tokens=int(getattr(usage_obj, "prompt_tokens", 0) or 0),
                completion_tokens=int(getattr(usage_obj, "completion_tokens", 0) or 0),
                total_tokens=int(getattr(usage_obj, "total_tokens", 0) or 0),
            )
        else:
            prompt_text = "\n".join(m.get("content", "") for m in messages)
            prompt_tokens = max(1, len(prompt_text))
            completion_tokens = max(1, len(text))
            usage = LlmUsage(prompt_tokens=prompt_tokens, completion_tokens=completion_tokens,
                             total_tokens=prompt_tokens + completion_tokens)
        return LlmResponse(text=text, usage=usage, provider=self.name, model=self.model)
