"""提示词加载器（落地设计 §12，蓝图 §13.3）。

三阶段提示词拆为独立 .txt 文件，按阶段读取，提示词与 Pydantic 契约分离：
- extract.txt：抽取阶段（完整）
- explain.txt：解释阶段（保留角色边界/硬规则/委婉沟通/语言，输出契约替换为解释 JSON）
- conflict.txt：冲突方案措辞阶段（保留硬规则 + 委婉沟通）

提示词与 schema.py 的 Pydantic 契约分离，便于独立校对与版本化。
- chat.txt：旅行常识对话（穿衣/季节/带什么/支付/入境/安全等），输出自然语言文本。
"""
from __future__ import annotations

from pathlib import Path

_PROMPT_DIR = Path(__file__).parent
_cache: dict[str, str] = {}


def load_prompt(stage: str) -> str:
    """按阶段名读取提示词文件。stage ∈ extract/explain/conflict/chat。"""
    if stage in _cache:
        return _cache[stage]
    filename = {"extract": "extract.txt", "explain": "explain.txt", "conflict": "conflict.txt",
                "chat": "chat.txt"}.get(stage)
    if filename is None:
        raise ValueError(f"未知提示词阶段: {stage}")
    path = _PROMPT_DIR / filename
    text = path.read_text(encoding="utf-8")
    _cache[stage] = text
    return text


def clear_cache() -> None:
    _cache.clear()


# 便捷常量
EXTRACT_PROMPT = lambda: load_prompt("extract")  # noqa: E731
EXPLAIN_PROMPT = lambda: load_prompt("explain")  # noqa: E731
CONFLICT_PROMPT = lambda: load_prompt("conflict")  # noqa: E731
CHAT_PROMPT = lambda: load_prompt("chat")  # noqa: E731
