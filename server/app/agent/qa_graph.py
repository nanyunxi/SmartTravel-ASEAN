"""问答轨 ReAct 智能体（LangChain create_react_agent 承载）。

把改造任务 1–6 的「理解 → 一跳选工具 → 执行 → 带出处回答」升级为
**LangChain 式智能对话**：LLM 每一轮自己决定——继续调用工具，还是信息已够、直接给出
自然语言回答（ReAct 循环），而不是先算好一份静态计划再执行。

为什么这样才"智能对话"：
- **自主决策**：调哪个工具、调几次、何时收尾，全部由 LLM 在循环中决定，不是规则硬编排；
- **自然语言综合**：最终回答由 LLM 把工具取到的事实综合成对话式文本，而不是把工具原文拼接；
- **多轮上下文**：把最近对话历史注入提示，「那明天呢」「它那边怎么样」这类指代能接上。

边界（不可破）：
- 事实靠工具取：所有数字/事实来自 `qa_tools` 返回，LLM 只做理解/决策/综合，不生成事实；
- 不编造：查不到就如实说明，工具失败/超时/预算耗尽走兜底；
- 规划轨不动、SSE 契约不变：本模块只产出 `QaOutcome`，由 `fsm._run_qa` 转成现有事件；
- 只读问答轨：不抽槽、不计轮次、不写 slots。

成本护栏：ReAct 循环有最大工具调用数上限，避免无限循环烧钱。
"""
from __future__ import annotations

import functools
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from langchain_core.messages import SystemMessage
from langchain_core.tools import StructuredTool
from langchain_openai import ChatOpenAI
from langgraph.prebuilt import create_react_agent
from pydantic import BaseModel

from app.agent import qa_router, qa_tools
from app.core.config import get_settings

logger = logging.getLogger("zhiyou.agent.qa_graph")

#: ReAct 循环里单次问答允许的最大工具调用次数（防无限循环烧钱）。
REACT_MAX_TOOL_CALLS = 6
#: 注入提示的历史对话条数（用户/助手各取最近若干条）。
HISTORY_TURNS = 4
#: 单次问答的整体超时（秒），超时走兜底。
REACT_TIMEOUT_S = 30.0


class QaToolArgs(BaseModel):
    """工具调用的统一参数模型。

    必须显式声明字段，否则 StructuredTool 会用 `**kwargs` 生成带
    `additionalProperties`/`default:null` 的 schema，模型端会以 400 拒绝
    （实测 glm-4-flash 对该 schema 不兼容）。
    """

    poi: str | None = None
    city: str | None = None
    date: str | None = None
    theme: str | None = None
    keyword: str | None = None
    query: str | None = None


# ---------------------------------------------------------------- 结果

@dataclass
class QaOutcome:
    """图最终产出，由 fsm._run_qa 转成现有 SSE 事件。"""

    text: str = ""
    citations: list[str] = field(default_factory=list)
    source: str = ""
    answer_source: str = "none"
    cache_hit: bool = False
    fresh_at: str | None = None
    plan: list[str] = field(default_factory=list)
    trace: list[dict] = field(default_factory=list)


# ---------------------------------------------------------------- 工具

_TOOL_DESC = {
    "fact_hours": "查本地台账的开放时间/营业时间",
    "fact_ticket": "查本地台账的票价/门票",
    "fact_taboo": "查本地台账的禁忌/注意事项",
    "fact_transfer": "查本地台账的交通/怎么去",
    "weather": "查天气（实况/预报，需城市与日期）",
    "recommend_pois": "推荐景点/文化/美食/住宿候选",
    "poi_search": "查具体 POI 位置/附近",
    "web_search": "联网检索本地台账没有的实时/最新信息（只作补充参考）",
}

#: 每个工具的参数字段（全部可选，避免工具调用校验失败；缺失的由工具层按原话补）。
_TOOL_ARGS: dict[str, tuple[str, ...]] = {
    "fact_hours": ("poi", "keyword"),
    "fact_ticket": ("poi", "keyword"),
    "fact_taboo": ("poi", "keyword"),
    "fact_transfer": ("poi", "keyword"),
    "weather": ("city", "date"),
    "recommend_pois": ("city", "theme"),
    "poi_search": ("poi", "keyword"),
    "web_search": ("query", "keyword"),
}

_NO_RESULT = "未查到可靠信息"


def _make_react_tools(db: Any, locale: str, collector: dict[str, Any]) -> list[StructuredTool]:
    """把 qa_tools 的每个工具包装成 LangChain StructuredTool。

    每次调用都记录 (tool, citations, text) 到 collector，供最终回答附出处。
    超过最大调用次数后返回提示，逼 LLM 收尾，避免无限循环。
    """

    def _build(name: str, description: str, fields: tuple[str, ...]):
        async def _run(**kwargs: Any) -> str:
            count = collector.get("calls", 0) + 1
            collector["calls"] = count
            collector.setdefault("tools", []).append(name)
            if count > REACT_MAX_TOOL_CALLS:
                return "已达到本次最多调用次数，请基于已有信息直接回答，不要再调用工具。"
            # 只保留该工具支持的参数，其余丢弃（防止模型乱传）。
            args = {k: v for k, v in kwargs.items() if k in fields and v}
            try:
                answer = await _execute(name, args, db, locale)
            except Exception as exc:  # 工具异常吞掉，不让问答把主链带崩
                logger.warning("react_tool_failed",
                               extra={"extra_fields": {"tool": name, "err": str(exc)}})
                return _NO_RESULT
            if answer is None or not answer.text:
                return _NO_RESULT
            collector.setdefault("citations", []).extend(answer.citations)
            if answer.source:
                collector.setdefault("sources", []).append(answer.source)
            if answer.fresh_at:
                collector.setdefault("fresh_at", answer.fresh_at.isoformat())
            collector.setdefault("answer_sources", []).append(answer.answer_source)
            return answer.text

        return StructuredTool.from_function(
            coroutine=_run, name=name, description=description,
            args_schema=QaToolArgs,  # 显式 schema，避免模型端 400 拒绝
        )

    async def _execute(tool: str, args: dict[str, Any], db: Any, locale: str):
        # 移出事件循环：同步 DB/HTTP 不阻塞 SSE。
        import anyio

        return await anyio.to_thread.run_sync(
            functools.partial(qa_tools.execute, tool, args, db=db, locale=locale)
        )

    return [_build(name, desc, fields) for name, (desc, fields) in
            ((n, (_TOOL_DESC[n], _TOOL_ARGS[n])) for n in _TOOL_DESC)]


# ---------------------------------------------------------------- 提示

_REACT_SYSTEM = """你是智游东盟的旅行助手，用自然、对话式的方式回答用户的旅行问题。
你可以调用工具获取事实，再把结果综合成自然的中文回答。

规则：
1. 涉及具体事实（开放时间、票价、天气、交通、位置、推荐等）必须先调用对应工具获取，不得凭记忆编造数字、价格、时间或景点信息；
2. 用户一次问了多件事时，逐个调用工具把每件事都查清楚，再综合回答，不要只答其中一件；
3. 工具返回「未查到可靠信息」时，就如实说明暂时没有可靠信息，不要硬凑或编造；
4. 优先用本地台账工具（fact_hours/fact_ticket/fact_taboo/fact_transfer/recommend_pois/poi_search）；
   但用户问「最新/实时/现在/目前/政策/规定/有没有变化」这类本地台账不会及时更新的信息时，**必须用 web_search**，不要用本地事实工具；
5. 调用工具时参数要填对：weather 传 city（城市名）与 date（today/tomorrow/day_after_tomorrow）；web_search 传 query（搜索词）；fact_* 传 poi（景点名）；recommend_pois 传 city 与 theme；
6. 回答要简洁自然、口语化，不要罗列工具返回的原始数据，也不要输出 JSON；
7. 信息足够后直接给出回答，不要再调用工具；不要重复调用同一个工具；
8. 用户说「那」「它」「这里」等指代时，结合上方「最近对话」与「当前会话上下文」理解，不要凭空猜地名。
"""


def _last_mentioned_place(history: list[dict]) -> str:
    """从历史对话里找**最近一次**提到的城市/景点，供「那/它/这里」指代消解。

    按时间正序扫描，取最后一个命中已知地名的位置；找不到返回空（不猜）。
    """
    known = list(qa_router._CITY_NAMES)
    # 常见景点后缀词，命中即视为地点（「独秀峰」「西街」等）
    place_hits: list[str] = []
    for h in history:
        text = str(h.get("text") or "")
        for name in known:
            if name in text:
                place_hits.append(name)
    if place_hits:
        return place_hits[-1]
    return ""


def _build_context_block(context: dict[str, str], history: list[dict]) -> str:
    """把当前上下文与最近对话历史拼成一段注入提示的文本。"""
    parts = ["## 当前会话上下文"]
    parts.append(f"- 目的地/城市：{context.get('destination') or context.get('city') or '未提供'}")
    parts.append(f"- 出行日期：{context.get('date') or '未提供'}")
    place = _last_mentioned_place(history)
    if place:
        parts.append(f"- 最近提到的地点（「那/它/这里」优先指代它）：{place}")
    if history:
        parts.append("## 最近对话（用于理解指代，如「那明天呢」「它那边怎么样」）")
        for h in history:
            role = h.get("role")
            text = str(h.get("text") or "").strip().replace("\n", " ")
            if not text:
                continue
            label = "用户" if role == "user" else "助手"
            parts.append(f"- {label}：{text[:120]}")
    return "\n".join(parts)


def _history_from_db(db: Any, conv_id: int) -> list[dict]:
    """从会话消息里取最近若干条对话，供多轮指代消解（只读，不修改）。"""
    if db is None or not conv_id:
        return []
    try:
        from app.models import Message

        rows = db.query(Message).filter(
            Message.conversation_id == conv_id
        ).order_by(Message.id.desc()).limit(HISTORY_TURNS * 2).all()
        out: list[dict] = []
        for r in reversed(rows):
            raw = r.content_json or {}
            text = raw.get("text") or raw.get("explain_text") or ""
            if not text:
                continue
            out.append({"role": r.role, "text": str(text)})
        return out
    except Exception:
        return []


# ---------------------------------------------------------------- 智能体构建

def build_react_agent(
    *,
    db: Any,
    locale: str,
    collector: dict[str, Any],
    llm_complete: Callable | None = None,
    model: Any = None,
) -> Any:
    """构建并编译 ReAct 智能体图。

    返回编译后的 LangGraph（agent ↔ tool 循环）。依赖走闭包，不放进状态。
    ``model`` 可注入（测试用假模型）；为空时按现有配置构造 ChatOpenAI。
    """
    tools = _make_react_tools(db, locale, collector)

    if model is None:
        model = _build_chat_model(llm_complete)

    def _prompt(state: dict) -> list:
        """动态系统提示：基础规则 + 当前上下文/历史 + 完整对话消息。

        注意：callable prompt 必须返回**送进模型的完整消息列表**（system + 用户/工具消息），
        只返回 system 会丢掉用户原话，模型端会以 400 拒绝（实测）。
        """
        context = state.get("context", {}) or {}
        history = state.get("history", []) or []
        system = SystemMessage(content=_REACT_SYSTEM + "\n" + _build_context_block(context, history))
        return [system] + list(state.get("messages", []) or [])

    return create_react_agent(
        model,
        tools,
        prompt=_prompt,
        name="qa_react",
    )


def _build_chat_model(llm_complete: Callable | None):
    """构造 LangChain ChatOpenAI（复用现有 OpenAI 兼容端点配置）。"""
    s = get_settings()
    if llm_complete is not None:
        # 测试注入：无法直接用我们的 complete 造 BaseChatModel，这里返回 None 让上层
        # 用桩；真实运行时走 ChatOpenAI。
        return None
    return ChatOpenAI(
        model=s.deepseek_model,
        api_key=s.deepseek_api_key,
        base_url=_normalize_base_url(s.deepseek_base_url),
        temperature=0,
        timeout=REACT_TIMEOUT_S,
        max_tokens=700,
    )


def _normalize_base_url(url: str) -> str:
    """裸域名补 /v1（OpenAI SDK 需要带 /v1 的 base_url）。"""
    u = (url or "").rstrip("/")
    from urllib.parse import urlparse

    path = (urlparse(u).path or "").rstrip("/")
    if path:
        return u
    return u + "/v1"


# ---------------------------------------------------------------- 执行

async def run_qa(
    *,
    text: str,
    locale: str,
    db: Any,
    context: dict[str, str] | None = None,
    pending_ask: str | None = None,
    fast_tool: str | None = None,
    fast_args: dict[str, str] | None = None,
    llm_complete: Callable | None = None,
    budget_exhausted: Callable[[], bool] | None = None,
    history: list[dict] | None = None,
    conv_id: int | None = None,
    model: Any = None,
) -> QaOutcome:
    """执行一次 ReAct 智能体问答，返回最终结果（由 fsm 转成 SSE）。

    Args:
        text: 用户原话。
        locale: 当前语言。
        db: 数据库会话（工具执行 + 历史读取用）。
        context: 只读上下文（目的地/城市/日期）。
        pending_ask: 当前追问项（仅进提示）。
        fast_tool: 规则快路径命中的工具（预算耗尽/测试时的确定性降级）。
        fast_args: 快路径参数。
        llm_complete: 可注入的 LLM 出口（测试用）。
        budget_exhausted: 预算闸门。
        history: 显式传入的多轮历史（优先）；为空时从 DB 读取。
        conv_id: 会话 id（历史从 DB 读取时用）。
        model: 可注入的 LangChain 聊天模型（测试用假模型）。

    Returns:
        QaOutcome：text / citations / source / answer_source / cache_hit / plan / trace。
    """
    started = time.monotonic()
    collector: dict[str, Any] = {"calls": 0, "tools": [], "citations": [],
                                 "sources": [], "answer_sources": []}

    # 预算耗尽：不调 LLM，退化为规则单跳（确定性、不烧钱）。
    if budget_exhausted and budget_exhausted():
        rule_tool = fast_tool or qa_router._rule_route(text)
        args = fast_args or qa_router._build_args(rule_tool or "", text, context or {})
        answer = await _exec_sync(rule_tool, args, db, locale)
        trace = [{"kind": "stage", "stage": "react", "detail": "budget_fallback"}]
        if answer is not None and answer.text:
            trace.append({"kind": "tool", "tool": rule_tool, "ok": True})
            return QaOutcome(text=answer.text, citations=answer.citations,
                             source=answer.source, answer_source=answer.answer_source,
                             cache_hit=answer.cache_hit,
                             fresh_at=answer.fresh_at.isoformat() if answer.fresh_at else None,
                             plan=[rule_tool], trace=trace)
        return QaOutcome(answer_source="none", trace=trace)

    # 多轮上下文：优先用显式传入的，否则从 DB 读。
    if history is None:
        history = _history_from_db(db, conv_id) if conv_id else []

    # 模型：优先用注入的假模型（测试）；否则按配置构造 ChatOpenAI。
    if model is None:
        model = _build_chat_model(llm_complete)
    if model is None:
        # 没有可用模型（测试只注入了 llm_complete，无真实配置）→ 退回规则单跳，保证可测。
        rule_tool = fast_tool or qa_router._rule_route(text)
        args = fast_args or qa_router._build_args(rule_tool or "", text, context or {})
        answer = await _exec_sync(rule_tool, args, db, locale)
        trace = [{"kind": "stage", "stage": "react", "detail": "no_model"}]
        if answer is not None and answer.text:
            return QaOutcome(text=answer.text, citations=answer.citations,
                             source=answer.source, answer_source=answer.answer_source,
                             cache_hit=answer.cache_hit,
                             plan=[rule_tool], trace=trace)
        return QaOutcome(answer_source="none", trace=trace)

    graph = build_react_agent(db=db, locale=locale, collector=collector, model=model)
    state = {
        "messages": [{"role": "user", "content": text}],
        "context": context or {},
        "history": history,
    }
    try:
        final = await graph.ainvoke(state)
    except Exception as exc:
        logger.warning("react_agent_failed", extra={"extra_fields": {"err": str(exc)}})
        return QaOutcome(answer_source="none",
                         trace=[{"kind": "stage", "stage": "react", "detail": "error"}])

    # 取最后一条 AI 消息作为最终回答。
    answer_text = _last_ai_text(final)
    if not answer_text:
        return QaOutcome(answer_source="none", trace=collector.get("tools", []))

    citations = list(collector.get("citations") or [])
    sources = list(collector.get("sources") or [])
    answer_sources = list(collector.get("answer_sources") or [])
    primary = answer_sources[0] if answer_sources else (collector.get("tools", ["react"])[0] if collector.get("tools") else "react")
    trace = [{"kind": "stage", "stage": "react", "detail": "done",
              "ms": int((time.monotonic() - started) * 1000)}]
    trace.extend({"kind": "tool", "tool": t, "ok": True} for t in collector.get("tools", []))
    return QaOutcome(
        text=answer_text,
        citations=citations[:5],
        source=sources[0] if sources else "",
        answer_source=primary,
        cache_hit=False,
        fresh_at=collector.get("fresh_at"),
        plan=list(collector.get("tools", [])),
        trace=trace,
    )


async def _exec_sync(tool: str | None, args: dict[str, Any], db: Any, locale: str):
    if not tool:
        return None
    import anyio

    return await anyio.to_thread.run_sync(
        functools.partial(qa_tools.execute, tool, args, db=db, locale=locale)
    )


def _last_ai_text(final: Any) -> str:
    """从图输出里取最后一条 AI 消息的文本。"""
    try:
        messages = final.get("messages") if isinstance(final, dict) else None
        if not messages:
            return ""
        for msg in reversed(messages):
            role = getattr(msg, "type", None) or (msg.get("type") if isinstance(msg, dict) else None)
            if role == "ai":
                content = getattr(msg, "content", None) or (msg.get("content") if isinstance(msg, dict) else "")
                if isinstance(content, str):
                    return content.strip()
                if isinstance(content, list):
                    return "".join(
                        c.get("text", "") if isinstance(c, dict) else str(c) for c in content
                    ).strip()
        return ""
    except Exception:
        return ""
