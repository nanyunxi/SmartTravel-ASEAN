"""旅行常识对话轨（提示词 `prompts/chat.txt`）。

为什么单独一条轨
----------------
规划轨（槽位抽取 → 求解 → 校验）只回答「排程」；事实轨（qa_tools）只回答台账里
有的票价/营业时间。实测里「需要带羽绒服吗」既没有规划信号也没有事实信号，
旧实现会掉进槽位抽取，被当成「没听懂」反复追问目的地——用户体感是「它只会排行程」。

本模块补上第三类：**旅行常识对话**。由 LLM 生成自然语言建议，但不是自由发挥：
- 上下文与实时天气由服务端注入，模型只能引用，不得自行编造温度/价格/时长；
- 签证/支付等政策类只给方向，不给承诺；
- 超时/失败返回 None，由调用方走静态兜底（问答轨不允许把主链带崩）。
"""
from __future__ import annotations

import asyncio
import logging
import re
from typing import Any

from app.core import clock

logger = logging.getLogger("zhiyou.agent.chat_qa")

#: 单次回答的硬上限（字符）。聊天不需要长文，超长直接截断，避免 SSE 一次性刷屏。
_MAX_CHARS = 600
#: LLM 超时（秒）：聊天轨是「可选增强」，超时就退回静态兜底，不能让用户干等。
_TIMEOUT_S = 8.0

_MARKDOWN_RE = re.compile(r"^[#>*\-\s]+", re.MULTILINE)


def _clean(text: str) -> str:
    text = (text or "").strip()
    # 去掉模型偶发加的 Markdown 标题/列表符号与代码块围栏（聊天气泡不渲染 Markdown）
    text = text.replace("```", "")
    text = _MARKDOWN_RE.sub("", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return text[:_MAX_CHARS]


def _context(snapshot: Any) -> dict[str, str]:
    """从会话快照只读提取上下文（目的地 / 城市 / 日期 / 同行人），不修改状态。"""
    out: dict[str, str] = {}
    if snapshot is None:
        return out
    slots = getattr(snapshot, "slots", None)
    if not isinstance(slots, dict):
        return out
    dest = slots.get("destination")
    if isinstance(dest, list) and dest:
        out["city"] = str(dest[0])
    elif isinstance(dest, str) and dest:
        out["city"] = dest
    date = slots.get("start_date") or slots.get("date")
    if isinstance(date, str) and date:
        out["date"] = date
    party = slots.get("party")
    if isinstance(party, dict):
        parts = []
        adults = int(party.get("adults") or 0)
        elders = int(party.get("elders") or 0)
        children = int(party.get("children") or 0)
        if adults:
            parts.append(f"{adults} 位成人")
        if elders:
            parts.append(f"{elders} 位老人")
        if children:
            parts.append(f"{children} 位儿童")
        if parts:
            out["party"] = "、".join(parts)
    return out


def _weather_line(context: dict[str, str]) -> str:
    """实时天气（可选增强）。查不到就明确写「未获取到」，模型不得自行补数字。"""
    city = context.get("city", "")
    if not city:
        return "未获取到（没有目的地，不要编造气温）"
    try:
        from app.integrations import weather as weather_mod

        hint = context.get("date") or "today"
        result = weather_mod.fetch_weather(city, hint)
    except Exception as exc:  # 网络/配额/未知城市都按「没有数据」处理
        logger.warning("chat_weather_failed", extra={"extra_fields": {"city": city, "err": str(exc)}})
        return "未获取到（查不到时不要编造气温）"
    if result is None:
        return "未获取到（查不到时不要编造气温）"
    return f"{result.city} {result.date} {result.text}（观测时间 {result.observed_at}，来源 {result.source}）"


def build_prompt(text: str, *, locale: str, context: dict[str, str],
                 weather: str, pending_ask: str | None) -> str:
    from app.agent.prompts import loader

    lines = [
        loader.load_prompt("chat"),
        "",
        "## 本次上下文",
        f"- 用户语言：{locale}",
        f"- 目的地 / 城市：{context.get('city') or '未提供'}",
        f"- 出行日期：{context.get('date') or '未提供（按当季给通用建议）'}",
        f"- 同行人：{context.get('party') or '未提供'}",
        f"- 实时天气：{weather}",
        f"- 系统当前正在追问：{pending_ask or '无'}",
        f"- 今天日期：{clock.today_iso()}",
        "",
        "## 用户这句话",
        text,
        "",
        "请直接输出回答正文（自然语言，不要 JSON，不要 Markdown 标题或列表符号）。",
    ]
    return "\n".join(lines)


async def answer_travel_question(
    text: str,
    *,
    locale: str,
    snapshot: Any = None,
    pending_ask: str | None = None,
    llm_complete=None,
) -> tuple[str, Any] | None:
    """旅行常识问题 → 自然语言回答。失败返回 None（调用方走静态兜底）。

    Returns:
        (answer_text, usage) 或 None。
    """
    text = (text or "").strip()
    if not text:
        return None
    context = _context(snapshot)
    weather = await asyncio.to_thread(_weather_line, context)
    prompt = build_prompt(text, locale=locale, context=context,
                          weather=weather, pending_ask=pending_ask)

    complete = llm_complete
    if complete is None:
        from app.llm.agent import complete as _complete

        complete = _complete
    try:
        from app.core.config import get_settings as _gs

        raw, usage = await asyncio.wait_for(
            complete(
                [{"role": "user", "content": prompt}],
                temperature=0.3,
                max_tokens=320,
                timeout_s=float(_gs().llm_read_timeout_s),
            ),
            timeout=_TIMEOUT_S,
        )
    except Exception as exc:
        logger.warning("chat_llm_failed", extra={"extra_fields": {"err": str(exc)}})
        return None

    cleaned = _clean(str(raw or ""))
    if not cleaned:
        return None
    # Task 7（P0-3）：签证/入境问题的主体核对守卫——答反 → 一次带纠正重生成 → 仍反降级。
    try:
        from app.validator.visa_subject_guard import (
            answer_subject_reversed,
            fallback_visa_answer,
            is_visa_question,
            regenerate_visa_answer,
        )

        if is_visa_question(text) and answer_subject_reversed(text, cleaned):
            fixed = await regenerate_visa_answer(text, cleaned, locale, model=None,
                                                 complete_fn=complete)
            if fixed and not answer_subject_reversed(text, fixed):
                return fixed, usage
            sources: list[str] = []
            try:
                from app.agent import entry_guide

                ans = await asyncio.to_thread(
                    entry_guide.guide, "visa", locale=locale, question=text)
                if ans is not None and ans.citations:
                    sources = list(ans.citations)[:3]
            except Exception:
                sources = []
            return fallback_visa_answer(locale, sources), usage
    except Exception:
        pass
    return cleaned, usage


async def stream_travel_question(
    text: str,
    *,
    locale: str,
    snapshot: Any = None,
    pending_ask: str | None = None,
    llm_stream=None,
    on_usage=None,
):
    """真 token 流式版本（Task 3，`STREAM_TOKENS=true` 时才被调用）。

    异步生成器：逐片产出文本增量（str）。与 `answer_travel_question` 共用同一份
    prompt 与上下文注入；失败**抛异常**（调用方回退非流式完整生成，再回退静态兜底）。
    超时按整体 `_TIMEOUT_S` 计算（`asyncio.timeout` **同 task** 取消，不能用
    `asyncio.wait_for`——那会把 `__anext__` 放进新 task 执行，pydantic-ai 内部的
    anyio cancel scope 会报 “Attempted to exit cancel scope in a different task”；
    2026-12-23 真实 LLM 流式实测踩到并修复）。
    不在此处做 `_clean` 全文后处理——调用方累积完成后调用 `clean_text()` 校验，
    如不一致用 `replace` 重发纠正后的完整文本。
    """
    src = (text or "").strip()
    if not src:
        raise RuntimeError("EMPTY_QUERY")
    context = _context(snapshot)
    weather = await asyncio.to_thread(_weather_line, context)
    prompt = build_prompt(src, locale=locale, context=context,
                          weather=weather, pending_ask=pending_ask)

    stream = llm_stream
    if stream is None:
        from app.llm.agent import stream_complete as _stream

        stream = _stream

    it = stream(
        [{"role": "user", "content": prompt}],
        temperature=0.3,
        max_tokens=320,
        on_usage=on_usage,
    ).__aiter__()
    try:
        async with asyncio.timeout(_TIMEOUT_S):
            while True:
                try:
                    chunk = await it.__anext__()
                except StopAsyncIteration:
                    break
                if chunk:
                    yield chunk
    except TimeoutError as exc:
        logger.warning("chat_llm_stream_timeout", extra={"extra_fields": {"err": str(exc)}})
        raise RuntimeError(f"LLM_TIMEOUT: {exc}") from exc
    except Exception as exc:
        logger.warning("chat_llm_stream_failed", extra={"extra_fields": {"err": str(exc)}},
                       exc_info=True)
        raise


def clean_text(raw: str) -> str:
    """对外暴露全文后处理（流式累积完成后校验用）。"""
    return _clean(str(raw or ""))
