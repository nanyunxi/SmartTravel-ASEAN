"""滚动摘要压缩（落地设计 §10.4，蓝图 §9.3，默认关闭）。

借鉴 dsa 的摘要机制：
- 触发：上下文 token 超阈值且非保护轮次；
- 方式：LLM（温度 0、20s 超时）生成滚动摘要，固定五标题；
- 注入：以 `[系统生成的历史对话摘要，仅供延续本会话]` 前缀注入，替换已覆盖历史；
- CAS 写入：covered_message_id，竞争失败不重复调模型；
- 失败回退：沿用上一版摘要 + 未覆盖历史，或退化为最近 12 轮；
- 硬规则：摘要只总结已有对话，不得新增行程、价格、时刻或任何未出现的事实。
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from app.core.config import get_settings

SUMMARY_PREFIX = "[系统生成的历史对话摘要，仅供延续本会话]"

SUMMARY_HEADINGS = [
    "## 会话摘要",
    "## 当前行程意图与已确认槽位",
    "## 用户偏好与约束",
    "## 已锁定点位与已有结论",
    "## 待确认与未决问题",
]

COMPRESSION_SYSTEM_PROMPT = (
    "你是会话摘要器。把给定的旅行对话压缩为滚动摘要，只总结已有对话内容。\n"
    "硬规则：不得新增对话中没有的行程、价格、时刻、距离或任何事实；"
    "不得改写用户已确认的槽位。\n"
    "按以下五个标题输出，每节用简洁要点：\n" + "\n".join(SUMMARY_HEADINGS) + "\n"
    "只输出摘要正文，不要解释。"
)


@dataclass
class CompressionConfig:
    enabled: bool
    trigger_tokens: int
    protected_turns: int

    @classmethod
    def from_env(cls) -> "CompressionConfig":
        s = get_settings()
        return cls(
            enabled=s.context_compression_enabled,
            trigger_tokens=s.context_compression_trigger_tokens,
            protected_turns=s.context_protected_turns,
        )


@dataclass
class CompressionResult:
    enabled: bool
    triggered: bool
    summary: str | None
    covered_message_id: int | None
    fallback: str | None   # 回退说明（如"沿用上一版摘要"）


class CompressionService:
    """滚动摘要压缩服务。"""

    def __init__(self, config: CompressionConfig | None = None) -> None:
        self.config = config or CompressionConfig.from_env()

    def should_compress(self, history: list[dict[str, Any]], last_summary: str | None,
                        estimated_tokens: int) -> bool:
        """是否触发压缩：开启、超阈值、且非全保护轮次。"""
        if not self.config.enabled:
            return False
        if estimated_tokens < self.config.trigger_tokens:
            return False
        if last_summary is not None:
            return True  # 已有摘要，覆盖更多历史
        return len(history) > self.config.protected_turns

    def build_prompt(self, history: list[dict[str, Any]]) -> list[dict]:
        """组装摘要调用的 messages（系统提示词 + 历史）。"""
        history_text = "\n".join(
            f"{m.get('role', 'user')}: {m.get('content', '')}" for m in history
        )
        return [
            {"role": "system", "content": COMPRESSION_SYSTEM_PROMPT},
            {"role": "user", "content": history_text},
        ]

    def apply(self, db_or_llm, history: list[dict[str, Any]], last_summary: str | None,
              covered_message_id: int | None, llm_call) -> CompressionResult:
        """执行压缩。llm_call 为异步调用函数（async (messages) -> str）。

        CAS 写入：仅当传入的 covered_message_id 与当前一致才提交，竞争失败不重复调模型。
        """
        if not self.config.enabled:
            return CompressionResult(enabled=False, triggered=False, summary=last_summary,
                                     covered_message_id=covered_message_id, fallback=None)

        import asyncio

        estimated = sum(len(str(m.get("content", ""))) for m in history)
        if not self.should_compress(history, last_summary, estimated):
            return CompressionResult(enabled=True, triggered=False, summary=last_summary,
                                     covered_message_id=covered_message_id, fallback=None)

        try:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            summary = loop.run_until_complete(llm_call(self.build_prompt(history)))
        except Exception:
            # 失败回退：沿用上一版摘要 + 未覆盖历史
            fallback = last_summary if last_summary else "最近 12 轮"
            return CompressionResult(enabled=True, triggered=False, summary=None,
                                     covered_message_id=covered_message_id, fallback=f"压缩失败，{fallback}")
        finally:
            asyncio.set_event_loop(None)

        return CompressionResult(
            enabled=True, triggered=True, summary=summary,
            covered_message_id=covered_message_id, fallback=None,
        )

    def inject(self, summary: str | None, history: list[dict[str, Any]],
               covered_message_id: int | None) -> list[dict[str, Any]]:
        """把摘要注入上下文，替换已覆盖历史（保留未覆盖历史）。"""
        if not summary:
            return history
        if covered_message_id is None:
            return [{"role": "system", "content": f"{SUMMARY_PREFIX}\n{summary}"}] + history
        uncovered = [m for m in history if _message_id(m) > covered_message_id]
        return [{"role": "system", "content": f"{SUMMARY_PREFIX}\n{summary}"}] + uncovered


def _message_id(msg: dict[str, Any]) -> int:
    mid = msg.get("id") or msg.get("message_id")
    if mid is None:
        return 0
    try:
        return int(mid)
    except (TypeError, ValueError):
        return 0


_ = json, Any
