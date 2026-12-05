"""DeepSeek 渠道适配（复用 `app/integrations/deepseek.py`，不改动其行为）。

现有 `chat()` 返回文本、失败抛 RuntimeError；本适配层包一层，补用量估计
（原函数不返回 usage，这里按字符做保守估算，供 provider trace 与匿名预算核对）。
"""
from __future__ import annotations

from app.integrations.deepseek import chat as _deepseek_chat
from app.llm.adapter import ChatAdapter, LlmResponse, LlmUsage


def _estimate_usage(prompt_text: str, completion_text: str) -> LlmUsage:
    # 粗略估算：约 1.6 字符/token（中文更密），仅用于计量核对，非精确值。
    prompt_tokens = max(1, round(len(prompt_text) / 1.6))
    completion_tokens = max(1, round(len(completion_text) / 1.6))
    return LlmUsage(prompt_tokens=prompt_tokens, completion_tokens=completion_tokens,
                    total_tokens=prompt_tokens + completion_tokens)


class DeepSeekAdapter(ChatAdapter):
    name = "deepseek"

    async def complete(
        self,
        messages: list[dict],
        *,
        json_mode: bool = False,
        temperature: float = 0.2,
        max_tokens: int = 1024,
    ) -> LlmResponse:
        text = await _deepseek_chat(messages, json_mode=json_mode, temperature=temperature)
        prompt_text = "\n".join(m.get("content", "") for m in messages)
        return LlmResponse(
            text=text,
            usage=_estimate_usage(prompt_text, text),
            provider=self.name,
            model=_model_name(),
        )


def _model_name() -> str:
    from app.core.config import get_settings

    return get_settings().deepseek_model
