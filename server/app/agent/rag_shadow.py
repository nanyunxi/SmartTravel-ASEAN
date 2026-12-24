"""RAG 影子对比（Task 3）。

用途
----
快路径上线前，用真实流量旁路跑一次单轮 RAG，与现有 ReAct 的答案做对比，产出
`rag_shadow_diff` 埋点，供离线评测与灰度决策参考。**不进入 SSE、不阻塞用户请求**：
- 默认比例 `RAG_SHADOW_RATIO=0`（关闭，零开销）；
- 抽样按查询指纹确定性判定，便于复现与测试；
- 任何异常（检索/LLM/渲染）都静默吞掉，返回 `None`，绝不影响主链路。

对比维度
--------
- `citation_hit`：RAG 是否给出带引用的回答；
- `number_conflict`：两路回答中数字集合的差异数量；
- `intent_match`：RAG 意图（可回答/部分可回答）与 ReAct 是否有答案是否一致；
- `conclusion_match`：关键信息（数字 + 中/英/越/泰词）的重叠度。

注意：影子对比**只做日志，不改变任何返回给用户的内容**，也不与门禁直接绑定——
门禁结论来自 `scripts/eval_rag_vs_react.py` 的离线评测。
"""
from __future__ import annotations

import logging
import re
from typing import Any, Awaitable, Callable

from app.agent.rag_generation import _query_hash

logger = logging.getLogger("zhiyou.agent.rag_shadow")

#: 数字抽取（与守卫一致：含千分位逗号）。
_NUM_RE = re.compile(r"\d+(?:[.,]\d+)*")
#: 关键信息词：CJK / 拉丁 / 泰文 / 越南语变音符，用于结论重叠度。
_TOKEN_RE = re.compile(r"[\u4e00-\u9fff]|[A-Za-zàáảãạăâđêôơưĂÂĐÊÔƠƯ]+"
                       r"|[\u0e00-\u0e7f]+")


def should_shadow(query: str, ratio: float) -> bool:
    """按查询指纹做确定性抽样。`ratio<=0` 恒为 False；`ratio>=1` 恒为 True。"""
    if ratio <= 0:
        return False
    if ratio >= 1:
        return True
    h = _query_hash(query)
    # 取指纹的前 8 位十六进制折算成 [0,1)
    frac = int(h[:8], 16) / float(0x100000000)
    return frac < ratio


def _nums(text: str) -> set[str]:
    return {n.replace(",", "") for n in _NUM_RE.findall(text or "")}


def _tokens(text: str) -> set[str]:
    return {t.lower() for t in _TOKEN_RE.findall(text or "") if len(t) >= 1}


def compare_answers(react_answer: str, rag_answer: str, *,
                    rag_citations: list[dict] | None = None) -> dict[str, Any]:
    """对比两路答案，返回结构化 diff（不写日志，便于单测）。"""
    rn = _nums(rag_answer)
    xn = _nums(react_answer)
    rt = _tokens(rag_answer)
    xt = _tokens(react_answer)
    union = rt | xt
    overlap = len(rt & xt) / len(union) if union else 0.0

    rag_answered = bool(rag_answer and rag_answer.strip()) and bool(rag_citations)
    react_answered = bool(react_answer and react_answer.strip())

    return {
        "citation_hit": rag_answered,
        "number_conflict": len(rn ^ xn),
        "rag_numbers": sorted(rn),
        "react_numbers": sorted(xn),
        "intent_match": (rag_answered == react_answered),
        "conclusion_match": round(overlap, 3),
        "rag_answer_len": len(rag_answer or ""),
        "react_answer_len": len(react_answer or ""),
    }


async def shadow_compare(
    db: Any,
    query: str,
    locale: str,
    react_answer: str,
    *,
    react_citations: list[str] | None = None,
    access_level: str = "public",
    ratio: float | None = None,
    rag_fn: Callable[..., Awaitable[Any]] | None = None,
) -> dict[str, Any] | None:
    """对一次请求做影子对比。未抽样或异常时返回 `None`（不阻塞、不进 SSE）。

    Args:
        db: 数据库会话。
        query: 用户原话。
        locale: 当前语言。
        react_answer: ReAct 主链路的答案。
        react_citations: ReAct 的引用（可选，仅用于日志）。
        access_level: 权限等级（透传给 RAG）。
        ratio: 抽样比例；缺省读配置 `RAG_SHADOW_RATIO`。
        rag_fn: 可注入的 RAG 调用（测试用），默认 `generate_rag_answer`。
    """
    if ratio is None:
        from app.core.config import get_settings

        ratio = get_settings().rag_shadow_ratio
    if not should_shadow(query, ratio):
        return None

    try:
        if rag_fn is None:
            from app.agent.rag_generation import generate_rag_answer as rag_fn

        res = await rag_fn(
            db, query, user_lang=locale, access_level=access_level,
            user_id=None, user_preferences="无",
        )
        diff = compare_answers(react_answer, res.answer,
                               rag_citations=res.citations)
        _tm = getattr(res, "timings", None) or {}
        diff.update({
            "route": "shadow",
            "fallback": res.fallback,
            "answer_source": getattr(res, "answer_source", None),
            "intent_type": res.intent_type,
            "confidence": getattr(res, "confidence", None),
            "guard_issues": [str(i).partition(":")[0] for i in (getattr(res, "issues", None) or [])],
            "pipeline_ms": _tm.get("pipeline_ms"),
            "llm_ms": _tm.get("llm_ms"),
            "locale": locale,
            "query_hash": _query_hash(query),
            "react_citations": len(react_citations or []),
        })
        logger.info("rag_shadow_diff", extra={"extra_fields": diff})
        return diff
    except Exception as ex:  # 影子失败绝不影响主流程
        logger.warning("rag_shadow_failed", extra={"extra_fields": {"err": str(ex)[:160]}})
        return None
