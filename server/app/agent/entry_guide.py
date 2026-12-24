"""入境游专项工具（重构提示词 §5 Stage 5.2）。

把签证政策、支付兑换、交通出行、应急联系、货币汇率等**实时/政策类**问题收敛到一个
只读工具：用目标语种术语构造联网检索，返回**带出处与查询时点**的结果。

铁律约束：
- **不编造**：只返回检索到的标题/摘要/链接，查不到返回 None，由 Agent 如实说明；
- **带出处**：每条结果都带来源链接，`fresh_at` 标注查询时点（签证/汇率等时效信息必须可溯）；
- **数字来自工具**：汇率/政策数字一律来自检索来源，Agent 只做转述与引用，不自行估算。
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from app.agent import glossary
from app.agent.qa_tools import Answer
from app.integrations import web_search as web_search_mod

logger = logging.getLogger("zhiyou.agent.entry_guide")

#: 支持的主题（与 glossary.GLOSSARY 对齐）。
TOPICS = ("visa", "payment", "transport", "emergency", "currency")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def guide(topic: str, *, city: str | None = None, locale: str = "zh-CN",
          max_results: int = 3, question: str | None = None) -> Answer | None:
    """按主题做联网检索，返回带出处与查询时点的回答；无结果返回 None。

    Task 7（P0-3）：`visa` 主题若带 `question`：
    - 检索查询按主体规范化（泰国游客免签 → 「泰国公民 入境中国 签证…」）；
    - 结果文本若把问题主体说反，降级为官方公告提示 + 来源，不输出倒置结论。
    """
    if topic not in TOPICS:
        return None
    hint = (city or "").strip()
    if topic == "visa" and question:
        from app.validator.visa_subject_guard import normalize_visa_query

        query = normalize_visa_query(question, locale) or glossary.build_query(topic, locale, hint)
    else:
        query = glossary.build_query(topic, locale, hint)
    if not query:
        return None
    results = web_search_mod.search(query, max_results=max_results)
    if not results:
        return None
    lines: list[str] = []
    citations: list[str] = []
    for i, r in enumerate(results, 1):
        title = (r.get("title") or "").strip()
        snippet = (r.get("snippet") or "").strip()
        url = (r.get("url") or "").strip()
        lines.append(f"{i}. {title}" + (f"：{snippet}" if snippet else ""))
        citations.append(f"{title}（{url}）" if snippet else str(url))
    text = "\n".join(lines)
    if topic == "visa" and question:
        from app.validator.visa_subject_guard import answer_subject_reversed, fallback_visa_answer

        if answer_subject_reversed(question, text):
            text = fallback_visa_answer(locale, citations)
    now = _now()
    return Answer(
        text=text,
        citations=citations,
        source=f"联网检索（{glossary.TOPIC_LABELS.get(topic, topic)}）",
        fresh_at=now,
        answer_source="entry_guide",
        cache_hit=False,
    )


def guide_block(topic: str, locale: str) -> str:
    """给提示词用的主题说明（告诉模型该主题该查什么、怎么呈现）。"""
    guide_text = glossary.TOPIC_GUIDE.get(topic, "")
    terms = "、".join(glossary.terms(topic, locale))
    return f"{glossary.TOPIC_LABELS.get(topic, topic)}：{guide_text}（相关说法：{terms}）"


def all_guide_blocks(locale: str) -> str:
    return "\n".join(guide_block(t, locale) for t in TOPICS)


def execute(topic: str, args: dict[str, Any] | None, *, db: Any = None,
            locale: str = "zh-CN") -> Answer | None:
    """统一执行入口（与 qa_tools.execute 同签名，便于注册表复用）。"""
    try:
        return guide(
            str(topic or ""),
            city=(args or {}).get("city"),
            locale=locale,
            question=(args or {}).get("question"),
        )
    except Exception as exc:
        logger.warning("entry_guide_failed", extra={"extra_fields": {"topic": topic, "err": str(exc)}})
        return None
