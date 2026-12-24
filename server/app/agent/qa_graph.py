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

import asyncio
import functools
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.tools import StructuredTool
from langchain_openai import ChatOpenAI
from langgraph.prebuilt import create_react_agent
from pydantic import BaseModel

from app.agent import qa_router, qa_tools
from app.core.config import get_settings
from app.validator.answer_guards import check_answer, downgrade_number_sentences

logger = logging.getLogger("zhiyou.agent.qa_graph")

#: ReAct 循环里单次问答允许的最大工具调用次数（防无限循环烧钱）。
REACT_MAX_TOOL_CALLS = 6
#: 注入提示的历史对话条数（用户/助手各取最近若干条）。
HISTORY_TURNS = 4
#: 兼容旧引用名的回退值；真实超时一律读配置 `REACT_TOTAL_TIMEOUT_S`（Task 1 接线）。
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
    #: Task 2：回答守卫结果（规则码列表）。空列表=通过；不阻断回答。
    guard_issues: list[str] = field(default_factory=list)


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


def _make_react_tools(db: Any, locale: str, collector: dict[str, Any],
                      on_progress: Callable[[str, dict], Any] | None = None) -> list[StructuredTool]:
    """把 qa_tools 的每个工具包装成 LangChain StructuredTool。

    每次调用都记录 (tool, citations, text) 到 collector，供最终回答附出处。
    超过最大调用次数后返回提示，逼 LLM 收尾，避免无限循环。

    `on_progress(kind, payload)`：可选进度回调（Task 2）。工具被调用时发 `tool`
    事件、首个工具前发 `state(RETRIEVE)`，让前端在 ReAct 工具循环期间看到过程进度
    （复用既有 state/tool 事件，不新增事件名）。回调可为同步或异步；异常被吞掉，
    绝不影响工具执行与回答。
    """
    state_sent = {"done": False}

    async def _notify(kind: str, payload: dict) -> None:
        if on_progress is None:
            return
        try:
            res = on_progress(kind, payload)
            if hasattr(res, "__await__"):
                await res
        except Exception as exc:  # 进度是增强，失败不影响主链
            logger.warning("react_progress_failed",
                           extra={"extra_fields": {"kind": kind, "err": str(exc)}})

    def _build(name: str, description: str, fields: tuple[str, ...]):
        async def _run(**kwargs: Any) -> str:
            count = collector.get("calls", 0) + 1
            collector["calls"] = count
            collector.setdefault("tools", []).append(name)
            if count > REACT_MAX_TOOL_CALLS:
                return "已达到本次最多调用次数，请基于已有信息直接回答，不要再调用工具。"
            # 过程进度：首个工具前发一次 RETRIEVE 状态，之后每个工具发 tool 事件。
            if not state_sent["done"]:
                await _notify("state", {"state": "RETRIEVE"})
                state_sent["done"] = True
            await _notify("tool", {"name": name, "status": "ok"})
            # 只保留该工具支持的参数，其余丢弃（防止模型乱传）。
            args = {k: v for k, v in kwargs.items() if k in fields and v}
            try:
                answer = await _execute(name, args, db, locale)
            except Exception as exc:  # 工具异常吞掉，不让问答把主链带崩
                logger.warning("react_tool_failed",
                               extra={"extra_fields": {"tool": name, "err": str(exc)}})
                await _notify("tool", {"name": name, "status": "error"})
                return _NO_RESULT
            if answer is None or not answer.text:
                return _NO_RESULT
            collector.setdefault("citations", []).extend(answer.citations)
            # 本轮工具返回的事实原文：守卫的数字可溯源证据之一（不另造数据）。
            collector.setdefault("tool_texts", []).append(answer.text)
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
回答前先读三样东西：
- 会话上下文（目的地/日期/同行）
- 历史偏好（仅作参考，不作为行程事实；**不得把推断当用户明说**）
- 可用工具（台账/天气/推荐/POI/联网）

规则：
1. 涉及具体事实（开放时间、票价、天气、交通、位置、推荐等）必须先调用对应工具获取，不得凭记忆编造数字、价格、时间或景点信息；
2. 用户一次问了多件事时，逐个调用工具把每件事都查清楚，再综合回答，不要只答其中一件；
3. 工具返回「未查到可靠信息」时，就如实说明暂时没有可靠信息，不要硬凑或编造；
   **尤其不要提任何工具没给过的地名**——本项目只覆盖广西，出现「大理」「丽江」这类
   外省地名一定是幻觉（实测发生过：问西街门票答出"到达大理后"）。
   查不到就只说"暂时查不到"，不要给替代地点、不要给估算数字；
4. 优先用本地台账工具（fact_hours/fact_ticket/fact_taboo/fact_transfer/recommend_pois/poi_search）；
   但用户问「最新/实时/现在/目前/政策/规定/有没有变化」这类本地台账不会及时更新的信息时，**必须用 web_search**，不要用本地事实工具；
5. 调用工具时参数要填对：weather 传 city（城市名）与 date（today/tomorrow/day_after_tomorrow）；web_search 传 query（搜索词）；fact_* 传 poi（景点名）；recommend_pois 传 city 与 theme；
6. 回答要简洁自然、口语化，不要罗列工具返回的原始数据，也不要输出 JSON；
7. 信息足够后直接给出回答，不要再调用工具；不要重复调用同一个工具；
8. 用户说「那」「它」「这里」等指代时，结合上方「最近对话」与「当前会话上下文」理解，不要凭空猜地名。

**「我该准备什么」类问题的专项要求**（如「下周带爸妈去阳朔，我该准备什么」）：
- 系统已把台账事实预先查好放在「## 已查到的台账事实」段里——**必须基于这些事实作答**，
  每件建议都要落到具体景点/时段/动作，并注明来自哪条事实；
- 输出**至少 3 件可执行事项**，不要泛泛而谈；
- **至少用上一条历史偏好**（如"你带老人，遇龙河竹筏对 70 岁以上有限制，改走滨江步道"）；
- 严禁「注意安全」「保持礼貌」「提前规划」「注意饮食卫生」这类通用空话——那不是建议，是废话；
- 台账里没有的部分明说"暂无可靠信息"，**不要用常识补**（实测：没有票务事实时模型编出外省地名）；
- 不要在回答里出现广西以外的地名。
"""


#: 触发"准备清单"专项要求的问法（确定性判定，不靠模型自己领悟）。
_PREP_TRIGGERS = (
    "准备什么", "要准备", "需要准备", "带什么", "要带什么", "该带",
    "注意事项", "要注意什么", "有什么要注意", "怎么准备",
    "prepare", "bring", "pack", "what should i",
    "chuẩn bị", "mang gì", "cần chuẩn bị",
    "เตรียมอะไร", "ต้องเตรียม",
)


def is_preparation_question(text: str) -> bool:
    """判断是否"出行准备"类问题（决定是否强制准备清单格式）。"""
    src = (text or "").strip().lower()
    if not src:
        return False
    return any(t.lower() in src for t in _PREP_TRIGGERS)


#: 准备类问题预取哪些台账类别（按对"准备什么"的用处排序）。
_PREP_FACT_CATEGORIES: tuple[str, ...] = ("taboo", "hours", "ticket", "transfer")


def prefetch_prep_facts(
    text: str,
    *,
    db: Any,
    locale: str,
    city: str = "",
    max_items: int = 6,
) -> tuple[str, list[str], list[str]]:
    """准备类问题的**确定性预取**：先查台账，再让模型组织语言。

    为什么必须预取（实测缺陷）：
    提示词写了"必须调工具、每件附出处"，但模型经常直接凭常识作答——
    实测「下周带爸妈去阳朔，我该准备什么」的答案 8 条建议**零出处**，
    还夹着"注意饮食卫生"这类空话。**不能只靠提示词自觉**。

    做法：从用户原话里定位地点（城市/景点），按 taboo → hours → ticket → transfer
    顺序查台账，把命中结果拼成一段"已查到的台账事实"注入提示词。
    模型因此有据可依，且这些事实自带 `source_quote`。

    Returns:
        `(事实文本, 引用列表, 来源列表)`；查不到时返回空文本（不编造）。
    """
    from app.agent import qa_router, qa_tools

    src = (text or "").strip()
    if not src:
        return "", [], []

    # 1) 定位地点：**具体景点优先于城市名**。
    #    为什么：台账事实挂在 POI 上（「遇龙河」「西街」），用城市名「阳朔」查不到
    #    （阳朔不是 POI 名）。原话里出现了具体景点就用它；没有才退到城市。
    place = ""
    # 先试原话里的具体景点名（用台账里真实存在的名字反查）
    try:
        from app.models import Poi

        candidates = (
            db.query(Poi)
            .filter(Poi.status == "active", Poi.category == "scenic")
            .all()
        )
        # 长名优先，避免「西街」被「西街口」之类短匹配抢走
        for poi in sorted(candidates, key=lambda p: -len(p.name_zh or "")):
            name = (poi.name_zh or "").strip()
            if len(name) >= 2 and name in src:
                place = name
                break
    except Exception as exc:  # 查询失败退回城市名
        logger.warning("prep_prefetch_poi_scan_failed",
                       extra={"extra_fields": {"err": str(exc)}})
    if not place:
        for name in qa_router._CITY_NAMES:
            if name in src:
                place = name
                break
    if not place:
        place = (city or "").strip()

    # 3) 兜底：原话只有城市/地名（「阳朔」不是 POI 名）时，
    #    取该城**热门景点**去查台账——用户问"去阳朔准备什么"，
    #    实际想知道的就是那几个主要景点的限制与时间。
    targets: list[str] = [place] if place else []
    # 城市名 → 台账里的 `pois.city` 口径。
    # **注意**：阳朔/兴坪这类县镇在库里 `city` 存的是上级市「桂林市」
    # （实测：`city='阳朔县'` 有 0 条 scenic，`city='桂林市'` 有 50 条）。
    # 直接用「阳朔」查会得到空结果，必须映射到地级市。
    _CITY_TO_LEDGER = {
        "阳朔": "桂林市", "兴坪": "桂林市", "遇龙河": "桂林市",
        "桂林": "桂林市", "南宁": "南宁市", "柳州": "柳州市",
        "北海": "北海市", "涠洲": "北海市", "崇左": "崇左市",
        "贺州": "贺州市", "黄姚": "贺州市", "百色": "百色市",
        "靖西": "百色市", "河池": "河池市", "来宾": "来宾市",
        "梧州": "梧州市", "玉林": "玉林市", "钦州": "钦州市",
        "防城港": "防城港市", "贵港": "贵港市",
    }
    city_key = ""
    for short, full in _CITY_TO_LEDGER.items():
        if short and short in (place or ""):
            city_key = full
            break
    if city_key:
        try:
            from app.models import Poi

            q = db.query(Poi).filter(
                Poi.status == "active", Poi.category == "scenic", Poi.city == city_key)
            # 用户明确说了区县（「阳朔」）→ 优先该区县的景点，再退到全市。
            # 不这么做的话，「去阳朔准备什么」会拿到桂林市区的独秀峰，
            # 与用户实际要去的地方不符（实测：两个场景答案一模一样）。
            district_hint = ""
            for short in ("阳朔", "兴坪", "龙胜", "荔浦", "资源", "全州", "恭城"):
                if short in (place or ""):
                    district_hint = short
                    break
            rows = q.all()
            if district_hint:
                local = [p for p in rows if district_hint in (p.district or "")]
                if local:
                    rows = local
            rows.sort(key=lambda p: (-(float(p.rating) if p.rating is not None else 0.0), p.id))
            for poi in rows[:3]:
                name = (poi.name_zh or "").strip()
                if name and name not in targets:
                    targets.append(name)
        except Exception as exc:
            logger.warning("prep_prefetch_city_fallback_failed",
                           extra={"extra_fields": {"err": str(exc)}})
    if not targets:
        return "", [], []

    # 2) 逐地点 × 逐类别查台账（同步 DB 调用移出事件循环由调用方保证）
    #    地点优先用原话里的具体景点，其次是该城热门景点——都查不到才算"无数据"。
    blocks: list[str] = []
    citations: list[str] = []
    sources: list[str] = []
    seen_text: set[str] = set()
    for target in targets:
        for category in _PREP_FACT_CATEGORIES:
            tool = f"fact_{category}"
            try:
                answer = qa_tools.execute(
                    tool, {"poi": target, "keyword": src}, db=db, locale=locale)
            except Exception as exc:  # 单个类别失败不影响其余
                logger.warning("prep_prefetch_failed",
                               extra={"extra_fields": {"tool": tool, "err": str(exc)}})
                continue
            if answer is None or not answer.text:
                continue
            text = answer.text.strip()
            # 同一句事实被多个类别/地点重复取到时只留一次
            if text in seen_text:
                continue
            seen_text.add(text)
            label = {"taboo": "禁忌/限乘", "hours": "开放时间",
                     "ticket": "门票", "transfer": "交通"}.get(category, category)
            blocks.append(f"- [{target}·{label}] {text}")
            citations.extend(c for c in answer.citations if c)
            if answer.source:
                sources.append(answer.source)
            if len(blocks) >= max_items:
                break
        if len(blocks) >= max_items:
            break
    if not blocks:
        return "", [], []
    header = "## 已查到的台账事实（必须优先使用；每件建议都要落到这些事实上并标注出处）"
    return header + "\n" + "\n".join(blocks), citations, sources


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


def _build_context_block(context: dict[str, str], history: list[dict],
                         memories: str = "", prep_facts: str = "") -> str:
    """把当前上下文、历史偏好、预取台账事实与最近对话拼成注入提示的文本。

    `memories` 是结构化记忆渲染后的一行行文本（`memory_tools.render_memories`），
    已带「[偏好]/[约束]/[否决过]/[目标]」标签与「（推断）」标记。
    `prep_facts` 是准备类问题的**确定性预取**结果（`prefetch_prep_facts`）。
    """
    parts = ["## 当前会话上下文"]
    parts.append(f"- 目的地/城市：{context.get('destination') or context.get('city') or '未提供'}")
    parts.append(f"- 出行日期：{context.get('date') or '未提供'}")
    place = _last_mentioned_place(history)
    if place:
        parts.append(f"- 最近提到的地点（「那/它/这里」优先指代它）：{place}")
    if memories.strip():
        parts.append("## 历史偏好（仅作参考，不作为行程事实；标「推断」的是猜的，别当用户明说）")
        parts.append(memories.strip())
    if prep_facts.strip():
        parts.append(prep_facts.strip())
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
    on_progress: Callable[[str, dict], Any] | None = None,
) -> Any:
    """构建并编译 ReAct 智能体图。

    返回编译后的 LangGraph（agent ↔ tool 循环）。依赖走闭包，不放进状态。
    ``model`` 可注入（测试用假模型）；为空时按现有配置构造 ChatOpenAI。
    """
    tools = _make_react_tools(db, locale, collector, on_progress=on_progress)

    if model is None:
        model = _build_chat_model(llm_complete)

    def _prompt(state: dict) -> list:
        """动态系统提示：基础规则 + 当前上下文/历史偏好/历史对话 + 完整对话消息。

        注意：callable prompt 必须返回**送进模型的完整消息列表**（system + 用户/工具消息），
        只返回 system 会丢掉用户原话，模型端会以 400 拒绝（实测）。
        """
        context = state.get("context", {}) or {}
        history = state.get("history", []) or []
        memories = state.get("memories", "") or ""
        prep_facts = state.get("prep_facts", "") or ""
        system = SystemMessage(
            content=_REACT_SYSTEM + "\n"
            + _build_context_block(context, history, memories, prep_facts))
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
        # Task 1：总超时接配置 `REACT_TOTAL_TIMEOUT_S`（默认 45s；超时走规则单跳/兜底，
        # 不得挂死）；单步 LLM 读超时由底层 SDK 的 timeout 兜底。
        timeout=float(s.react_total_timeout_s),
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


# ---------------------------------------------------------------- 回答守卫（Task 2）
def _guard_evidence(collector: dict[str, Any]) -> str:
    """守卫证据：本轮工具返回的事实原文 + 引用/出处，全部取自 collector，不另造数据。"""
    parts: list[str] = []
    for key in ("tool_texts", "citations", "sources"):
        val = collector.get(key)
        if isinstance(val, list):
            parts.extend(str(v) for v in val if v)
    return "\n".join(parts)


def _rule_codes(issues: list[str]) -> list[str]:
    """从守卫消息里抽出规则码（`number_not_traceable` 等），用于埋点与 trace。"""
    codes: list[str] = []
    for issue in issues:
        code = issue.partition(":")[0].strip()
        if code and code not in codes:
            codes.append(code)
    return codes


async def _guard_final_answer(
    answer_text: str,
    collector: dict[str, Any],
    *,
    locale: str,
    access_level: str = "public",
    guard_complete: Callable | None = None,
    model: Any = None,
) -> tuple[str, list[str]]:
    """对 ReAct 最终回答跑守卫，命中时允许**一次**带失败原因的重生成。

    纪律（Task 2）：
    - 守卫口径与单轮 RAG 共用 `app.validator.answer_guards`（数字/内部字段/权限）。
    - 命中后重生成一次（消耗既有 LLM 预算）；仍失败时只把**无出处数字句**降级为
      「暂无确切数字，建议向官方确认」，并**清除泄露词**——不得整段回答丢失。
    - 守卫结果不阻断回答，只记入 `guard_issues`。
    """
    evidence = _guard_evidence(collector)
    issues = check_answer(answer_text, evidence=evidence, access_level=access_level,
                          user_lang=locale, require_language=False)
    if issues:
        # 记录触发干预的规则码：即使重生成/清除后已无残留，也如实记下来。
        trigger_codes = _rule_codes(issues)
        corrected = await _regenerate_once(
            answer_text, issues, evidence,
            guard_complete=guard_complete, model=model)
        if corrected:
            recheck = check_answer(corrected, evidence=evidence,
                                   access_level=access_level, user_lang=locale,
                                   require_language=False)
            if not recheck:
                return corrected, []
            answer_text, issues = corrected, recheck
    else:
        trigger_codes = []

    # 降级：无出处数字句 → 固定提示；泄露词直接清除。
    number_codes = [c for c in _rule_codes(issues) if c == "number_not_traceable"]
    if number_codes:
        answer_text = downgrade_number_sentences(answer_text, evidence)
    leak_words = [w for w in ("chunk_id", "access_level", "doc_title", "intent_type",
                              "confidence", "score", "VIP", "会员", "内部价", "折扣")
                  if w in answer_text]
    if leak_words:
        for w in leak_words:
            answer_text = answer_text.replace(w, "")
        issues = check_answer(answer_text, evidence=evidence,
                              access_level=access_level, user_lang=locale,
                              require_language=False)
    remaining = _rule_codes(issues)
    # 干预后仍有违规按实际记；干预后清零但确实触发过守卫的，记触发码（如实）。
    return answer_text, remaining or trigger_codes


async def _regenerate_once(
    answer_text: str, issues: list[str], evidence: str,
    *,
    guard_complete: Callable | None = None,
    model: Any = None,
) -> str | None:
    """带失败原因的一次重生成（失败返回 None，交由降级兜底）。"""
    reasons = "\n".join(f"- {i}" for i in issues[:5])
    prompt = (
        "你是旅行助手，负责修正上一轮回答。规则：\n"
        "1. 删掉或改为「暂无确切数字，建议向官方确认」所有没有出处依据的数字；\n"
        "2. 删除任何内部字段名或会员/折扣等分级敏感词；\n"
        "3. 其余内容保持，只输出修正后的完整回答，不要解释。\n\n"
        f"已知出处依据：\n{evidence[:1500]}\n\n"
        f"上一轮回答：\n{answer_text}\n\n"
        f"未通过项：\n{reasons}"
    )
    try:
        if guard_complete is not None:
            res = await guard_complete([{"role": "user", "content": prompt}],
                                       temperature=0)
            text = res[0] if isinstance(res, (tuple, list)) else res
        elif model is not None:
            res = await model.ainvoke([
                SystemMessage(content="只输出修正后的完整回答，不要解释。"),
                HumanMessage(content=prompt),
            ])
            content = getattr(res, "content", None)
            text = content if isinstance(content, str) else (
                _last_ai_text(res) if isinstance(res, dict) else "")
        else:
            return None
    except Exception as exc:  # 重生成失败不阻断，走降级
        logger.warning("answer_guard_regenerate_failed",
                       extra={"extra_fields": {"err": str(exc)[:160]}})
        return None
    text = (text or "").strip()
    return text or None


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
    user_id: int | None = None,
    memories: str | None = None,
    access_level: str = "public",
    guard_complete: Callable | None = None,
    on_progress: Callable[[str, dict], Any] | None = None,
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
        access_level: 用户权限等级，决定权限守卫口径（默认 public）。
        guard_complete: 可注入的守卫重生成 LLM 出口（签名同 `app.llm.agent.complete`）。

    Returns:
        QaOutcome：text / citations / source / answer_source / cache_hit / plan / trace，
        另有 `guard_issues`（Task 2 守卫规则码）。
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

    # 历史偏好：显式传入优先；否则按 user_id 从结构化记忆里召回。
    # 问答轨（尤其「我该准备什么」）比槽位抽取需要更多偏好上下文，故放宽到 4 条；
    # 约束/否决/目标已按类型优先召回，2 条上限容易把「带老人」这类关键约束挤掉。
    # **仅作参考，不作为行程事实**——渲染时已带该标注，模型不得当权威。
    if memories is None:
        memories = ""
        if user_id is not None and db is not None:
            try:
                from app.agent import memory_tools

                memories = memory_tools.memory_facts_for_prompt(db, user_id, limit=4)
            except Exception as exc:  # 记忆读取失败不影响问答
                logger.warning("memory_recall_failed",
                               extra={"extra_fields": {"err": str(exc)}})
                memories = ""
    # 任务6：把"这轮读到了哪几条记忆"记进 trace（只记条数与 kind，不记原文）
    if memories:
        collector.setdefault("memory_lines", len([x for x in memories.splitlines() if x.strip()]))
        collector.setdefault("memory_kinds",
                             [x.split("]")[0].lstrip("- [") for x in memories.splitlines() if "]" in x])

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

    # 准备类问题：**确定性预取台账事实**（不靠模型自觉调工具）。
    # 实测：提示词写了"必须调工具、附出处"，模型仍会凭常识作答、零出处。
    # 这里先查一遍台账，把结果注入提示词，模型只能基于事实组织语言。
    prep_facts = ""
    if is_preparation_question(text) and db is not None:
        import anyio

        try:
            prep_facts, _pf_cites, _pf_sources = await anyio.to_thread.run_sync(
                functools.partial(
                    prefetch_prep_facts, text, db=db, locale=locale,
                    city=str((context or {}).get("city") or ""),
                )
            )
            if prep_facts:
                collector.setdefault("citations", []).extend(_pf_cites)
                collector.setdefault("sources", []).extend(_pf_sources)
                collector.setdefault("tools", []).append("prefetch_prep")
                collector["prep_prefetched"] = len(_pf_cites)
        except Exception as exc:
            logger.warning("prep_prefetch_error", extra={"extra_fields": {"err": str(exc)}})
            prep_facts = ""

    graph = build_react_agent(db=db, locale=locale, collector=collector, model=model,
                              on_progress=on_progress)
    state = {
        "messages": [{"role": "user", "content": text}],
        "context": context or {},
        "history": history,
        "memories": memories,
        "prep_facts": prep_facts,
    }
    try:
        # Task 1：一次 run_qa 全轮上限 `REACT_TOTAL_TIMEOUT_S`（默认 45s）。
        # 超时不挂死：走规则单跳/现有兜底（与预算耗尽同路径），trace 如实标注。
        final = await asyncio.wait_for(
            graph.ainvoke(state),
            timeout=float(get_settings().react_total_timeout_s),
        )
    except asyncio.TimeoutError:
        logger.warning("react_total_timeout",
                       extra={"extra_fields": {"timeout_s": get_settings().react_total_timeout_s}})
        rule_tool = fast_tool or qa_router._rule_route(text)
        args = fast_args or qa_router._build_args(rule_tool or "", text, context or {})
        answer = await _exec_sync(rule_tool, args, db, locale)
        trace = [{"kind": "stage", "stage": "react", "detail": "total_timeout_fallback"}]
        if answer is not None and answer.text:
            trace.append({"kind": "tool", "tool": rule_tool, "ok": True})
            return QaOutcome(text=answer.text, citations=answer.citations,
                             source=answer.source, answer_source=answer.answer_source,
                             cache_hit=answer.cache_hit,
                             fresh_at=answer.fresh_at.isoformat() if answer.fresh_at else None,
                             plan=[rule_tool], trace=trace)
        return QaOutcome(answer_source="none", trace=trace)
    except Exception as exc:
        logger.warning("react_agent_failed", extra={"extra_fields": {"err": str(exc)}})
        return QaOutcome(answer_source="none",
                         trace=[{"kind": "stage", "stage": "react", "detail": "error"}])

    # 取最后一条 AI 消息作为最终回答。
    answer_text = _last_ai_text(final)
    if not answer_text:
        return QaOutcome(answer_source="none", trace=collector.get("tools", []))

    # ---- 幻觉地名护栏（确定性，不靠提示词自觉）----
    # 实测：问「西街门票多少钱」，台账无票务事实，模型答出「到达大理后…」。
    # 本项目只覆盖广西，出现外省地名一定是编的——直接清掉并记 trace。
    try:
        from app.agent.prep_check import scrub_foreign_places

        answer_text, _foreign = scrub_foreign_places(answer_text, locale=locale)
        if _foreign:
            collector.setdefault("foreign_place_scrubbed", []).append(_foreign)
            logger.warning("foreign_place_scrubbed",
                           extra={"extra_fields": {"place": _foreign}})
    except Exception as exc:
        logger.warning("foreign_place_check_failed",
                       extra={"extra_fields": {"err": str(exc)}})

    citations = list(collector.get("citations") or [])
    sources = list(collector.get("sources") or [])
    answer_sources = list(collector.get("answer_sources") or [])
    primary = answer_sources[0] if answer_sources else (collector.get("tools", ["react"])[0] if collector.get("tools") else "react")
    trace = [{"kind": "stage", "stage": "react", "detail": "done",
              "ms": int((time.monotonic() - started) * 1000)}]
    # 任务6：问答轨 trace 记录"读了哪条记忆、用了哪个工具"
    if collector.get("memory_lines"):
        trace.append({"kind": "memory", "recalled": int(collector["memory_lines"]),
                      "kinds": collector.get("memory_kinds") or []})
    trace.extend({"kind": "tool", "tool": t, "ok": True} for t in collector.get("tools", []))

    # 「准备什么」类问题做硬验收（任务2）：3 件以上可执行事项 + 用上记忆 + 有出处 +
    # 无通用空话。检查结果进 trace，**不阻断回答**（回答已生成，拦下反而让用户空等）。
    if is_preparation_question(text):
        try:
            from app.agent.prep_check import check_preparation

            check = check_preparation(answer_text, memories=memories, citations=citations,
                                      anonymous=user_id is None)
            trace.append(check.as_trace())
            if not check.passed:
                logger.info("prep_check_failed",
                            extra={"extra_fields": {"reasons": check.reasons}})
        except Exception as exc:
            logger.warning("prep_check_error", extra={"extra_fields": {"err": str(exc)}})

    # ---- Task 2：回答守卫（数字可溯源 / 内部字段 / 权限），与单轮 RAG 共用口径 ----
    # 不阻断回答：命中时一次带原因的重生成，仍失败则降级数字句、清除泄露词。
    guard_issues: list[str] = []
    try:
        answer_text, guard_issues = await _guard_final_answer(
            answer_text, collector, locale=locale,
            access_level=access_level, guard_complete=guard_complete, model=model,
        )
    except Exception as exc:
        logger.warning("answer_guard_failed", extra={"extra_fields": {"err": str(exc)}})
        guard_issues = []
    if guard_issues:
        trace.append({"kind": "guard", "issues": guard_issues})
        logger.info("answer_guard_issues", extra={"extra_fields": {"issues": guard_issues}})

    return QaOutcome(
        text=answer_text,
        citations=citations[:5],
        source=sources[0] if sources else "",
        answer_source=primary,
        cache_hit=False,
        fresh_at=collector.get("fresh_at"),
        plan=list(collector.get("tools", [])),
        trace=trace,
        guard_issues=guard_issues,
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
