"""伪流式分段（Task 2）：把整段解释/回答切成小片、带节奏地发 explain_delta。

为什么需要它
------------
前端/SSE 传输早已支持增量（store `+=` 追加、`stream-caret`、`getReader`、
`X-Accel-Buffering: no`），但后端此前是**整段**发送：行程解释 `_chunk(...,6)` 无延时
瞬时刷完，问答/闲聊整段 `explain_delta` 一次性吐出。用户体感是"答案瞬间全出"，
没有渐进感，长答案尤其突兀。

本模块把整段文本切成小片，每片之间 `await asyncio.sleep(...)` 拉开节奏，总时长按文本
长度在 `[min_ms, max_ms]` 区间内分布。**不阻塞事件循环**：sleep 是协程，其余请求照常。

节奏参数集中在此，可经环境变量配置（见 `core/config.py`），便于调快或关闭
（把 min/max 设成 0 即退化为瞬时整段，与改造前行为一致）。
"""
from __future__ import annotations

import asyncio
from typing import AsyncIterator


def chunk_text(text: str, size: int) -> list[str]:
    """按固定字符数切片；空文本返回 `[""]`（与既有 `_chunk` 口径一致，保证有事件可发）。"""
    return [text[i:i + size] for i in range(0, len(text), size)] or [text]


def _delay_ms(text_len: int, n_chunks: int, min_ms: int, max_ms: int) -> float:
    """每片之间的延时（毫秒）。

    总时长随文本长度在 `[min_ms, max_ms]` 内插值：短文本快、长文本慢，
    再均摊到各片。`n_chunks` 为 0 时按 1 处理，避免除零。
    """
    if min_ms <= 0 or max_ms <= 0:
        return 0.0
    frac = min(1.0, max(0.0, text_len / 800.0))
    total_ms = min_ms + (max_ms - min_ms) * frac
    return total_ms / max(1, n_chunks)


async def stream_explain(
    text: str,
    *,
    purpose: str | None = None,
    size: int = 6,
    min_ms: int | None = None,
    max_ms: int | None = None,
) -> AsyncIterator[dict]:
    """把整段文本按 `size` 切片，逐片产出 `explain_delta` 事件，片间带节奏。

    Args:
        text: 完整文本（正文 + 出处 + 拉回语可整体传入，顺序与拼接结果不变）。
        purpose: 可选 `explain`/`qa`/`chat`，透传到事件 data（标题语义用）。
        size: 每片字符数（保持小粒度）。
        min_ms/max_ms: 总时长区间（毫秒）；显式传 0 表示不延时（瞬时整段）。
            缺省（None）时从 `core/config.py` 读 `explain_stream_min_ms/max_ms`。

    产出的事件 data 只含 `text` 与可选 `purpose`，**不新增事件名**。
    """
    if min_ms is None or max_ms is None:
        from app.core.config import get_settings

        s = get_settings()
        min_ms = s.explain_stream_min_ms if min_ms is None else min_ms
        max_ms = s.explain_stream_max_ms if max_ms is None else max_ms
    chunks = chunk_text(text, size)
    if not chunks:
        return
    per_delay = _delay_ms(len(text), len(chunks), min_ms, max_ms)
    for i, chunk in enumerate(chunks):
        data: dict = {"text": chunk}
        if purpose is not None:
            data["purpose"] = purpose
        yield {"event": "explain_delta", "data": data}
        # 最后一片不再 sleep；sleep 是协程，不阻塞事件循环。
        if i < len(chunks) - 1 and per_delay > 0:
            await asyncio.sleep(per_delay / 1000.0)
