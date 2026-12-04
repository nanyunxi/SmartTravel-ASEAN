"""DeepSeek 集成（§3/§13）：重试、超时、熔断、用量统计。

- 超时 >LLM_TIMEOUT 重试 1 次（8s）→ 熔断 60s → 抛 LLM_UNAVAILABLE
- 全局并发 ≤ LLM_MAX_CONCURRENCY（信号量）
- 结构化输出用 response_format=json_object；Pydantic 校验失败由调用方决定重试
"""
from __future__ import annotations

import asyncio
import time

import httpx

from app.core.config import get_settings

_break_until = 0.0


def _circuit_open() -> bool:
    return time.monotonic() < _break_until


def _open_break(seconds: float = 60.0) -> None:
    global _break_until
    _break_until = time.monotonic() + seconds


async def chat(messages: list[dict], json_mode: bool = False, temperature: float = 0.2) -> str:
    """返回模型文本。失败按 §13 降级：调用方捕获异常走兜底。"""
    s = get_settings()
    if not s.deepseek_api_key:
        raise RuntimeError("DEEPSEEK_API_KEY 未配置")
    if _circuit_open():
        raise RuntimeError("LLM_UNAVAILABLE")

    sem = getattr(chat, "_sem", None)
    if sem is None:
        sem = asyncio.Semaphore(s.llm_max_concurrency)
        chat._sem = sem  # type: ignore[attr-defined]

    body: dict = {
        "model": s.deepseek_model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": 1024,
    }
    if json_mode:
        body["response_format"] = {"type": "json_object"}

    attempts = [(s.llm_timeout, 1), (8, 1)]
    last_exc: Exception | None = None
    async with sem:  # type: ignore[union-attr]
        for timeout, _n in attempts:
            try:
                async with httpx.AsyncClient(timeout=timeout) as client:
                    res = await client.post(
                        f"{s.deepseek_base_url}/chat/completions",
                        headers={"Authorization": f"Bearer {s.deepseek_api_key}"},
                        json=body,
                    )
                if res.status_code in (429, 402):
                    _open_break()
                    raise RuntimeError("LLM_UNAVAILABLE")
                res.raise_for_status()
                return str(res.json()["choices"][0]["message"]["content"])
            except (httpx.TimeoutException, httpx.HTTPStatusError) as exc:
                last_exc = exc
                continue
            except RuntimeError:
                raise
    _open_break()
    raise RuntimeError(f"LLM_TIMEOUT: {last_exc}")
