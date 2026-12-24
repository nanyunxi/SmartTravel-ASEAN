"""主对话 Agent（重构提示词 §2 / §4.3 / Stage 2）。

把原先纠缠在 `fsm.py` 里的"意图理解 / 追问 / 纠正 / 指代消解 / 问答"统一到一个
**LangGraph `create_react_agent` 循环**：LLM 每一轮自主决定调工具、追问还是收尾。

架构纪律（红线）：
1. **对话状态只有一份**：全部放在 `DialogueRuntime`（graph state 的可变承载），
   规划服务无状态，是一次纯函数调用；
2. **规划交接只走结构化 `PlanningBrief`**：`submit_brief` 的参数是强约束的
   `PlanningBrief`，LLM 不能直接吐自由文本给规划器（文案生成与数据生成分离）；
3. **所有数字来自工具**：事实/天气/检索走 `qa_tools`，规划数字走确定性规划服务，
   LLM 不生成任何数字；查不到如实说明；
4. **`validate()` 独立重算**：由 `services/planning.py` 保证，3 轮修复上限生效。

工具集（§4.3）：
- 只读事实工具：直接复用 `qa_tools` 的 8 个工具（多语 + 出处），不另造；
- 规划工具：`submit_brief(brief)` —— 触发规划服务并落库；
- 上下文工具：`get_conversation_state()` / `get_last_plan()` —— 支撑指代消解；
- 状态工具：`ask_slot`（结构化追问，产出 `ask` 事件）、`update_brief`（纠正/补充）。

所有工具都有显式 `args_schema`（避免模型端 400），调用次数有上限、有超时兜底。
本模块只产出**内部事件**（11 种契约事件名），由 `sse_adapter` 收敛后交前端。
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
from pydantic import BaseModel, Field

from app.agent import entry_guide, glossary, qa_graph, qa_tools
from app.agent.sse_adapter import (
    ask_ev,
    conflict_ev,
    done_ev,
    error_ev,
    plan_ev,
    slots_ev,
    state_ev,
    tool_ev,
    warning_ev,
)
from app.core.config import get_settings
from app.schemas.brief import Intent, PlanningBrief
from app.schemas.slots import Locale, OriginIn, SlotsIn
from app.services import planning as planning_svc

logger = logging.getLogger("zhiyou.agent.dialogue_graph")

#: 单轮对话允许的最大工具调用次数（防无限循环烧钱，复用 REACT_MAX_TOOL_CALLS 思路）。
DIALOGUE_MAX_TOOL_CALLS = 8
#: 单轮整体超时（秒），超时走兜底。
DIALOGUE_TIMEOUT_S = 45.0
#: 注入提示的历史对话条数。
HISTORY_TURNS = 4


# ---------------------------------------------------------------- 参数 schema

class SubmitBriefArgs(BaseModel):
    """`submit_brief` 的强约束参数：必须是一份校验通过的 `PlanningBrief`。"""

    slots: SlotsIn = Field(default_factory=SlotsIn)
    intent: Intent = "new"
    corrections: list[str] = Field(default_factory=list)
    unresolved: list[str] = Field(default_factory=list)
    language: Locale = "vi-VN"
    source_of: dict[str, str] = Field(default_factory=dict)
    ready: bool = False


class AskSlotArgs(BaseModel):
    """结构化追问：产出 `ask` 事件（普通追问不给选项，确认卡才给选项）。"""

    slot: str
    question_key: str
    options: list[dict] = Field(default_factory=list)
    summary: dict | None = None


class UpdateBriefArgs(BaseModel):
    """纠正 / 补充：把用户新给的值合并进当前 Brief（只合并显式提供的字段）。"""

    days: int | None = None
    origin_name: str | None = None
    origin_name_zh: str | None = None
    party_adults: int | None = None
    party_elders: int | None = None
    party_children: int | None = None
    budget_cny: float | None = None
    diet: list[str] | None = None
    interests: list[str] | None = None
    rhythm: str | None = None
    must_visit: list[int] | None = None
    start_date: str | None = None
    start_time: str | None = None
    destination: list[str] | None = None
    max_cities: int | None = None
    lodging_area: str | None = None
    meal_pref: list[str] | None = None
    correction: str | None = None


class EmptyArgs(BaseModel):
    """无参工具的显式 schema（避免 `**kwargs` 生成模型端不兼容的 schema）。"""


class EntryGuideArgs(BaseModel):
    """入境游专项工具参数：主题 + 可选城市。"""

    topic: str
    city: str | None = None


# ---------------------------------------------------------------- 运行时状态

@dataclass
class DialogueRuntime:
    """一轮对话的可变状态（对话状态只有一份，全部在这里）。"""

    db: Any
    locale: str
    conv_id: int | None = None
    owner: dict[str, Any] = field(default_factory=dict)
    brief: PlanningBrief = field(default_factory=PlanningBrief)
    corrections: list[str] = field(default_factory=list)
    #: 当前等待用户作答的追问项（slot/question_key/options/summary）。
    awaiting: dict[str, Any] | None = None
    #: 上一轮已生成的行程（供「跟上次一样」指代）。
    last_plan: dict[str, Any] | None = None
    #: 内部 SSE 事件队列（工具执行时追加，run_dialogue 统一吐出）。
    events: list[dict] = field(default_factory=list)
    #: 出处/来源收集（问答轨复用）。
    citations: list[str] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)
    answer_sources: list[str] = field(default_factory=list)
    #: 最新一次工具结果的时效时点（联网检索/天气等），供回答标注查询时间。
    fresh_at: str | None = None
    tool_calls: int = 0
    plan_produced: bool = False
    conflict_pending: bool = False
    history: list[dict] = field(default_factory=list)
    budget_exhausted: Callable[[], bool] | None = None
    #: 当前轮用户原话（签证主体核对/检索规范化用；Task 7）
    user_text: str = ""

    def emit(self, ev: dict) -> None:
        self.events.append(ev)

    def bump_tool(self) -> bool:
        """记录一次工具调用；超上限返回 True（工具应据此收尾）。"""
        self.tool_calls += 1
        return self.tool_calls > DIALOGUE_MAX_TOOL_CALLS


# ---------------------------------------------------------------- 工具实现

def _resolve_origin(name: str) -> OriginIn | None:
    """把用户说的出发地解析成带坐标的 `OriginIn`；解析不到返回 None（不猜）。"""
    from app.agent.slot_policy import city_origin
    from app.agent.trip_object_decision import resolve_place

    raw = (name or "").strip()
    if not raw:
        return None
    place = resolve_place(raw)
    if place is not None:
        _city, lat, lng, label = place
        return OriginIn(name=label, name_zh=label, lat=lat, lng=lng, poi_id=None)
    city = city_origin(raw)
    if city is not None:
        cn, lat, lng, label = city
        return OriginIn(name=label, name_zh=label, lat=lat, lng=lng, poi_id=None)
    return None


def _merge_brief(runtime: DialogueRuntime, args: UpdateBriefArgs) -> tuple[PlanningBrief, str]:
    """把 `update_brief` 的显式字段合并进当前 Brief，返回 (新 Brief, 说明)。"""
    slots = runtime.brief.slots
    update: dict[str, Any] = {}
    for key in ("days", "budget_cny", "diet", "interests", "rhythm", "must_visit",
                "start_date", "start_time", "destination", "max_cities",
                "lodging_area", "meal_pref"):
        value = getattr(args, key, None)
        if value is not None:
            update[key] = value
    if args.party_adults is not None or args.party_elders is not None or args.party_children is not None:
        party = slots.party.model_copy()
        if args.party_adults is not None:
            party.adults = args.party_adults
        if args.party_elders is not None:
            party.elders = args.party_elders
        if args.party_children is not None:
            party.children = args.party_children
        update["party"] = party
    if args.origin_name:
        origin = _resolve_origin(args.origin_name)
        if origin is None:
            return runtime.brief, ""
        update["origin"] = origin
    if not update:
        return runtime.brief, ""
    new_slots = slots.model_copy(update=update)
    brief = runtime.brief.with_slots(new_slots)
    if args.correction:
        brief = brief.model_copy(update={"corrections": list(brief.corrections) + [args.correction]})
    return brief, "已更新"


def _provided_slot_names(args: UpdateBriefArgs) -> set[str]:
    """`update_brief` 显式提供了哪些槽位（用于记入 `source_of`，供完整性判定）。"""
    provided: set[str] = set()
    for key in ("days", "budget_cny", "diet", "interests", "rhythm", "must_visit",
                "start_date", "start_time", "destination", "max_cities",
                "lodging_area", "meal_pref"):
        if getattr(args, key, None) is not None:
            provided.add(key)
    if args.party_adults is not None or args.party_elders is not None or args.party_children is not None:
        provided.add("party")
    if args.origin_name:
        provided.add("origin")
    return provided


def _make_fact_tools(runtime: DialogueRuntime) -> list[StructuredTool]:
    """把 `qa_tools` 的 8 个只读事实工具包装成 StructuredTool（复用，不另造）。"""

    def _build(name: str, description: str, fields: tuple[str, ...]):
        async def _run(**kwargs: Any) -> str:
            if runtime.bump_tool():
                return "已达到本次最多调用次数，请基于已有信息直接回答，不要再调用工具。"
            args = {k: v for k, v in kwargs.items() if k in fields and v}
            import anyio

            try:
                answer = await anyio.to_thread.run_sync(
                    functools.partial(qa_tools.execute, name, args, db=runtime.db, locale=runtime.locale)
                )
            except Exception as exc:
                logger.warning("dialogue_tool_failed",
                               extra={"extra_fields": {"tool": name, "err": str(exc)}})
                runtime.emit(tool_ev(name, "failed"))
                return qa_graph._NO_RESULT
            runtime.emit(tool_ev(name, "ok"))
            if answer is None or not answer.text:
                return qa_graph._NO_RESULT
            runtime.citations.extend(answer.citations)
            if answer.source:
                runtime.sources.append(answer.source)
            runtime.answer_sources.append(answer.answer_source)
            if answer.fresh_at:
                runtime.fresh_at = answer.fresh_at.isoformat()
            return answer.text

        return StructuredTool.from_function(
            coroutine=_run, name=name, description=description, args_schema=qa_graph.QaToolArgs,
        )

    return [_build(name, desc, fields) for name, (desc, fields) in
            ((n, (qa_graph._TOOL_DESC[n], qa_graph._TOOL_ARGS[n])) for n in qa_graph._TOOL_DESC)]


def _make_dialogue_tools(runtime: DialogueRuntime) -> list[StructuredTool]:
    """组装主对话 Agent 的完整工具集。"""
    tools = _make_fact_tools(runtime)

    async def entry_guide_tool(topic: str, city: str | None = None, **_: Any) -> str:
        """入境游专项（签证/支付/交通/应急/汇率）：联网实查，带出处与查询时点。"""
        if runtime.bump_tool():
            return "已达到本次最多调用次数，请基于已有信息直接回答，不要再调用工具。"
        runtime.emit(tool_ev("entry_guide", "running"))
        import anyio

        try:
            answer = await anyio.to_thread.run_sync(
                functools.partial(entry_guide.execute, topic,
                                  {"city": city, "question": runtime.user_text},
                                  db=runtime.db, locale=runtime.locale)
            )
        except Exception as exc:
            logger.warning("entry_guide_tool_failed",
                           extra={"extra_fields": {"topic": topic, "err": str(exc)}})
            runtime.emit(tool_ev("entry_guide", "failed"))
            return qa_graph._NO_RESULT
        runtime.emit(tool_ev("entry_guide", "ok"))
        if answer is None or not answer.text:
            return qa_graph._NO_RESULT
        runtime.citations.extend(answer.citations)
        if answer.source:
            runtime.sources.append(answer.source)
        runtime.answer_sources.append(answer.answer_source)
        if answer.fresh_at:
            runtime.fresh_at = answer.fresh_at.isoformat()
        return answer.text

    tools.append(StructuredTool.from_function(
        coroutine=entry_guide_tool, name="entry_guide",
        description="入境游实时信息（签证政策/支付兑换/交通班次/应急联系/货币汇率）：联网检索并附来源与查询时点",
        args_schema=EntryGuideArgs,
    ))

    async def get_conversation_state(**_: Any) -> str:
        """返回当前会话状态（已收集的槽位、等待的追问、上次行程），供指代消解。"""
        b = runtime.brief
        lines = [
            f"- 意图：{b.intent}",
            f"- 天数：{b.slots.days}",
            f"- 出发地：{(b.slots.origin.name_zh or b.slots.origin.name) if b.slots.origin else '未提供'}",
            f"- 同行：成人{b.slots.party.adults}/老人{b.slots.party.elders}/儿童{b.slots.party.children}",
            f"- 预算：{b.slots.budget_cny if b.slots.budget_cny is not None else '未定'}",
            f"- 目的地：{'、'.join(b.slots.destination) if b.slots.destination else '未定'}",
            f"- 等待用户作答：{runtime.awaiting.get('slot') if runtime.awaiting else '无'}",
        ]
        if runtime.last_plan:
            lines.append(f"- 上次行程：{len(runtime.last_plan.get('plan', {}).get('days', []))} 天")
        return "\n".join(lines)

    async def get_last_plan(**_: Any) -> str:
        """返回上次生成的行程概要（天数/站点），支撑「跟上次一样但少一个景点」。"""
        if not runtime.last_plan:
            return "（暂无已生成的行程）"
        plan = runtime.last_plan.get("plan", {})
        days = plan.get("days", [])
        lines = [f"上次行程共 {len(days)} 天："]
        for d in days:
            names = " → ".join(s.get("name_zh", "") for s in d.get("stops", []))
            lines.append(f"第{d.get('day_index')}天：{names}")
        return "\n".join(lines)

    async def ask_slot(slot: str, question_key: str, options: list[dict] | None = None,
                       summary: dict | None = None, **_: Any) -> str:
        """结构化追问：产出 `ask` 事件，并标记本轮等待用户作答。"""
        runtime.awaiting = {"slot": slot, "question_key": question_key,
                            "options": list(options or []), "summary": summary}
        runtime.emit(ask_ev(slot, question_key, list(options or []),
                            **({"summary": summary} if summary else {})))
        return f"已向用户提出关于「{slot}」的问题，请等待用户回答，不要再调用其他工具。"

    async def update_brief(**kwargs: Any) -> str:
        """把用户纠正/补充的值合并进当前 Brief，产出 `slots` 事件。"""
        args = UpdateBriefArgs.model_validate(kwargs)
        brief, note = _merge_brief(runtime, args)
        if note == "":
            return "没有可更新的字段；如需修改请明确给出新值（如天数、出发地、人数）。"
        # 记录用户显式确认的槽位来源，供编排层完整性判定（避免重复追问已确认项）。
        provided = _provided_slot_names(args)
        if provided:
            brief = brief.model_copy(update={
                "source_of": {**brief.source_of, **{name: "user" for name in provided}},
            })
        runtime.brief = brief
        runtime.emit(slots_ev(brief.slots.model_dump(),
                              missing=brief.missing_required(),
                              assumed=[]))
        return f"已更新规划信息（{note}）。若信息已齐备且用户确认，请调用 submit_brief。"

    async def submit_brief(**kwargs: Any) -> str:
        """把结构化 `PlanningBrief` 交给确定性规划服务（红线 1：唯一交接通道）。"""
        args = SubmitBriefArgs.model_validate(kwargs)
        brief = PlanningBrief.model_validate(args.model_dump())
        # 交接门槛：origin 必须已确认（无默认值，铁律 1）。
        if not brief.is_ready():
            missing = brief.missing_required()
            return (f"信息不齐备，缺少必填项：{missing}。请先用 ask_slot 向用户确认，"
                    f"不要带着默认值进入求解。")
        runtime.emit(state_ev("SOLVE"))
        try:
            outcome = await planning_svc.plan(brief, db=runtime.db)
        except Exception as exc:
            logger.warning("submit_brief_failed", extra={"extra_fields": {"err": str(exc)}})
            runtime.emit(error_ev("SOLVER_ERROR", "规划服务暂时不可用，请稍后重试。"))
            return "规划服务暂时不可用，请稍后重试。"
        runtime.emit(state_ev("VALIDATE"))
        for w in (outcome.validation.warnings if outcome.validation else []):
            runtime.emit(warning_ev(str(w.get("code", "VALIDATE")), str(w.get("message", "")),
                                    list(w.get("refs", []) or [])))
        if not outcome.ok and outcome.conflict_options:
            runtime.conflict_pending = True
            runtime.emit(conflict_ev(outcome.conflict_options, "explain.conflict.reason.budget"))
            # 终态 done 由编排层统一发出（工具只产结构化事件，不抢终态）。
            return "当前需求排不出可行行程，已向用户提供可选方案，请等待用户选择。"
        if not outcome.ok:
            runtime.emit(warning_ev("VALIDATE_FAILED", outcome.message, []))
            return outcome.message
        # 落库（编排层职责）：拿到 itinerary_id 供 plan 事件与前端存档。
        runtime.emit(state_ev("PLAN_READY"))
        itinerary_id = planning_svc.persist_result(
            brief, outcome.plan, db=runtime.db, owner=runtime.owner,
            conversation_id=runtime.conv_id, validation=outcome.validation,
        )
        runtime.last_plan = {"itinerary_id": itinerary_id, "plan": outcome.plan.plan,
                             "status": outcome.plan.status}
        runtime.plan_produced = True
        runtime.emit(plan_ev(itinerary_id, outcome.plan.plan))
        runtime.emit(state_ev("EXPLAIN"))
        return "行程已生成并通过校验，请向用户简洁说明行程要点。"

    tools.append(StructuredTool.from_function(
        coroutine=get_conversation_state, name="get_conversation_state",
        description="查看当前会话已收集的规划信息与等待项（用于理解「那/它/跟上次一样」等指代）",
        args_schema=EmptyArgs,
    ))
    tools.append(StructuredTool.from_function(
        coroutine=get_last_plan, name="get_last_plan",
        description="查看上一次生成的行程概要（用于「跟上次一样但少一个景点」这类修改）",
        args_schema=EmptyArgs,
    ))
    tools.append(StructuredTool.from_function(
        coroutine=ask_slot, name="ask_slot",
        description="当缺少必填信息（如出发地）时，向用户提出结构化追问；普通追问不给选项",
        args_schema=AskSlotArgs,
    ))
    tools.append(StructuredTool.from_function(
        coroutine=update_brief, name="update_brief",
        description="把用户纠正或补充的规划信息（天数/出发地/人数/预算/目的地等）合并进当前需求",
        args_schema=UpdateBriefArgs,
    ))
    tools.append(StructuredTool.from_function(
        coroutine=submit_brief, name="submit_brief",
        description="信息齐备且用户确认后，提交结构化 PlanningBrief 触发确定性规划服务；参数必须是校验通过的 PlanningBrief",
        args_schema=SubmitBriefArgs,
    ))
    return tools


# ---------------------------------------------------------------- 提示

_DIALOGUE_SYSTEM = """你是「智游东盟」的旅行对话助手，服务对象是东盟入境游客。用户可能用中文、英语、越南语或泰语提问，请用与用户相同的语言回答。

你的职责：
1. 理解用户意图：规划新行程 / 修改已有行程 / 事实查询 / 旅行常识 / 闲聊。
2. 通过自然对话收集规划所需信息：天数、出发地（必须用户确认，不得假设）、人数、预算、兴趣、饮食、出行日期、目的地。
3. 信息齐备且用户确认后，调用 submit_brief 提交结构化 PlanningBrief。事实与规划问题一律调用工具，不得自己作答。

不可违反的规则：
- 所有数字、价格、时间、距离、营业时间、POI 信息必须来自工具返回。严禁凭记忆编造。查不到就如实说"暂时没有可靠信息"。
- 你不得自行排程、计算费用或给出路线顺序——那是确定性规划服务的职责。
- 用户说"不是""改成""对了"等纠正时，调用 update_brief 更新需求，不要重新问一遍已确认的信息。
- 用户指代"那里/它/明天"时，先调用 get_conversation_state / get_last_plan 结合历史理解，不要凭空猜。
- 用户问规划外的问题（签证、支付、天气、门票、禁忌、交通、推荐、闲聊）时，正常用工具回答，不要把它当成行程槽位，也不要反问行程信息。
- 涉及"最新/现在/政策/规定"的实时信息必须用联网检索工具 web_search，不用本地台账。
- 缺少出发地等必填信息时，调用 ask_slot 直接追问（普通追问不给选项）；信息齐备且用户确认后调用 submit_brief。
- 回答简洁自然、口语化，不输出 JSON 或工具原始数据。
"""


def _build_context_block(runtime: DialogueRuntime) -> str:
    """把当前 Brief 与最近对话拼成注入提示的文本（支撑多轮指代）。"""
    b = runtime.brief
    parts = ["## 当前会话状态"]
    parts.append(f"- 意图：{b.intent}；天数：{b.slots.days}；出发地："
                 f"{(b.slots.origin.name_zh or b.slots.origin.name) if b.slots.origin else '未提供'}")
    if runtime.awaiting:
        parts.append(f"- 正在等待用户回答：{runtime.awaiting.get('slot')}")
    if runtime.history:
        parts.append("## 最近对话（用于理解指代）")
        for h in runtime.history:
            role = h.get("role")
            text = str(h.get("text") or "").strip().replace("\n", " ")
            if not text:
                continue
            label = "用户" if role == "user" else "助手"
            parts.append(f"- {label}：{text[:120]}")
    return "\n".join(parts)


def _system_prompt(runtime: DialogueRuntime) -> str:
    """基础规则 + 当前语种关键术语 + 入境游主题指引 + 会话状态。

    术语按用户语种注入（Stage 5.1），让 Agent 用用户的语言组织回答、用目标语种
    构造联网检索词，避免机翻硬凑。
    """
    parts = [_DIALOGUE_SYSTEM]
    glossary_block = glossary.glossary_block(runtime.locale)
    if glossary_block:
        parts.append("## 当前语种关键术语（签证/支付/交通/应急/货币）\n" + glossary_block)
    guide_block = entry_guide.all_guide_blocks(runtime.locale)
    if guide_block:
        parts.append("## 入境游主题查询指引\n" + guide_block)
    parts.append(_build_context_block(runtime))
    return "\n".join(parts)


# ---------------------------------------------------------------- 智能体构建

def build_dialogue_agent(runtime: DialogueRuntime, *, model: Any = None) -> Any:
    """构建并编译主对话 ReAct 智能体图。"""
    tools = _make_dialogue_tools(runtime)
    if model is None:
        model = _build_chat_model()

    def _prompt(state: dict) -> list:
        system = SystemMessage(content=_system_prompt(runtime))
        return [system] + list(state.get("messages", []) or [])

    return create_react_agent(model, tools, prompt=_prompt, name="dialogue_agent")


def _build_chat_model():
    s = get_settings()
    return ChatOpenAI(
        model=s.deepseek_model,
        api_key=s.deepseek_api_key,
        base_url=qa_graph._normalize_base_url(s.deepseek_base_url),
        temperature=0,
        timeout=DIALOGUE_TIMEOUT_S,
        max_tokens=900,
    )


# ---------------------------------------------------------------- 执行

async def run_dialogue(
    *,
    text: str,
    runtime: DialogueRuntime,
    model: Any = None,
) -> Any:
    """执行一轮主对话，返回 `DialogueOutcome`（含内部事件与最终回答）。

    降级：预算耗尽 / 无可用模型 → 规则单跳（事实问法）或追问出发地，保证不崩、不烧钱。
    """
    started = time.monotonic()
    runtime.user_text = text or ""
    runtime.emit(state_ev("EXTRACT"))

    # 预算耗尽，或（未注入模型且真实 LLM 未配置）→ 规则兜底，不调 LLM、不烧钱。
    # 注意：`model=None` 时 `build_dialogue_agent` 会按配置构造真实 ChatOpenAI，
    # 因此只有在确实没有可用 LLM（缺 key）时才退化为规则单跳。
    llm_available = model is not None or bool(get_settings().deepseek_api_key)
    if (runtime.budget_exhausted and runtime.budget_exhausted()) or not llm_available:
        fallback = await _fallback(text, runtime, started)
        return fallback

    try:
        graph = build_dialogue_agent(runtime, model=model)
        state = {"messages": [{"role": "user", "content": text}]}
        final = await graph.ainvoke(state)
    except Exception as exc:
        logger.warning("dialogue_agent_failed", extra={"extra_fields": {"err": str(exc)}})
        runtime.emit(error_ev("INTERNAL", "对话服务暂时不可用，请重试。"))
        runtime.emit(done_ev(latency_ms=int((time.monotonic() - started) * 1000)))
        return DialogueOutcome(events=list(runtime.events), text="", answer_source="none")

    answer_text = _last_ai_text(final)
    # Task 7（P0-3）：签证/入境问题的「主体核对」守卫——主体答反 → 一次重生成 → 仍反降级。
    try:
        from app.validator.visa_subject_guard import (
            answer_subject_reversed,
            fallback_visa_answer,
            is_visa_question,
            regenerate_visa_answer,
        )

        if is_visa_question(text) and answer_subject_reversed(text, answer_text):
            fixed = await regenerate_visa_answer(text, answer_text, runtime.locale, model=model)
            if fixed and not answer_subject_reversed(text, fixed):
                answer_text = fixed
            else:
                answer_text = fallback_visa_answer(runtime.locale, list(runtime.citations))
    except Exception:
        pass
    latency_ms = int((time.monotonic() - started) * 1000)
    return DialogueOutcome(
        events=list(runtime.events),
        text=answer_text,
        citations=list(runtime.citations),
        sources=list(runtime.sources),
        answer_source=runtime.answer_sources[0] if runtime.answer_sources else "react",
        fresh_at=runtime.fresh_at,
        latency_ms=latency_ms,
        awaiting=runtime.awaiting,
        plan_produced=runtime.plan_produced,
        conflict_pending=runtime.conflict_pending,
    )


@dataclass
class DialogueOutcome:
    """一轮主对话的产出（内部事件 + 最终回答）。"""

    events: list[dict] = field(default_factory=list)
    text: str = ""
    citations: list[str] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)
    answer_source: str = "none"
    fresh_at: str | None = None
    latency_ms: int = 0
    awaiting: dict[str, Any] | None = None
    plan_produced: bool = False
    conflict_pending: bool = False


async def _fallback(text: str, runtime: DialogueRuntime, started: float) -> DialogueOutcome:
    """规则兜底：事实问法单跳；否则缺出发地就追问，不猜、不烧钱。"""
    from app.agent import qa_router

    rule_tool = qa_router._rule_route(text)
    if rule_tool:
        context = qa_router._context(None)
        args = qa_router._build_args(rule_tool, text, context)
        runtime.emit(tool_ev(rule_tool, "running"))
        import anyio

        answer = await anyio.to_thread.run_sync(
            functools.partial(qa_tools.execute, rule_tool, args, db=runtime.db, locale=runtime.locale)
        )
        runtime.emit(tool_ev(rule_tool, "ok" if answer else "failed"))
        if answer and answer.text:
            runtime.citations.extend(answer.citations)
            runtime.answer_sources.append(answer.answer_source)
            return DialogueOutcome(events=list(runtime.events), text=answer.text,
                                   citations=list(runtime.citations),
                                   answer_source=answer.answer_source,
                                   latency_ms=int((time.monotonic() - started) * 1000))
    if runtime.brief.slots.origin is None:
        runtime.awaiting = {"slot": "origin", "question_key": "ask.origin", "options": [], "summary": None}
        runtime.emit(ask_ev("origin", "ask.origin", []))
        runtime.emit(done_ev(awaiting_user=True, await_key="origin",
                             latency_ms=int((time.monotonic() - started) * 1000)))
        return DialogueOutcome(events=list(runtime.events), latency_ms=int((time.monotonic() - started) * 1000))
    runtime.emit(done_ev(awaiting_user=True,
                         latency_ms=int((time.monotonic() - started) * 1000)))
    return DialogueOutcome(events=list(runtime.events), latency_ms=int((time.monotonic() - started) * 1000))


def _last_ai_text(final: Any) -> str:
    """从图输出里取最后一条 AI 消息的文本（与 qa_graph 同口径）。"""
    return qa_graph._last_ai_text(final)
