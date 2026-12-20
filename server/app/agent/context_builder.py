"""抽取上下文构造器（结构化状态上下文，**不启用** CompressionService）。

用户诉求：不要无限塞历史对话、不要因为上下文变长而更慢、模型只基于当前必要
状态理解输入、回复要快且不被旧信息污染。

本模块的做法是「少给历史，多给状态」：
- 只给 7 段结构化内容，绝不逐条喂 user/assistant 历史（历史只取「上一轮短答」一句）；
- 按 P0→P6 优先级收集，超预算时从 P6 开始**确定性裁剪**（先裁事实引用，再裁记忆，
  再裁上一轮短答，最后裁活动对象）；P0/P1/P2 永不裁剪；
- 裁剪结果记进 `included_sections` / `omitted_sections`，只用于测试、日志与审计，
  绝不进 prompt；
- 当前用户输入完整保留：即使它本身超出预算也不截断，改为 `used_fallback=True`
  让调用方走规则抽取兜底并记 warning（不静默截断用户话）。

为什么不用 `CompressionService`：它要再调一次 LLM 做摘要，与「提速」目标相反；
`tests/test_p19_agent_wiring.py` 也有源码守卫禁止在 fsm 里实例化它。

优先级（与设计一致）：

| 段 | 内容 | 是否必留 |
|---|---|---|
| P0 user_input | 本轮用户输入（原文，不截断） | 必留 |
| P1 pending_ask | 当前正在等待回答的那一个问题 | 必留 |
| P2 confirmed_slots / assumed_defaults | 已确认槽位 / 默认假设（分开标注） | 必留 |
| P3 active_trip | 当前活动对象（城市 / 住宿区域 / source_message_id） | 可裁 |
| P4 previous_short_answer | 上一轮用户短答（≤24 字，最多 1 条） | 可裁 |
| P5 memory | 历史偏好（最多 2 条，每条 ≤120 字） | 可裁 |
| P6 fact_reference | 用户明确问某天/某点时的单日 plan 摘要（≤300 字） | 先裁 |
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from app.agent import slot_policy
from app.agent.memory import MemoryService
from app.core.config import get_settings
from app.models import Itinerary, Message
from app.schemas.slots import Locale, SlotsIn

logger = logging.getLogger("zhiyou.agent.context")

# ---------------- 固定 prompt 骨架 ----------------

_PROMPT_PREFIX = "你是行程需求抽取器。请只根据下面信息抽取本轮新字段。"

SEC_USER_INPUT = "user_input"
SEC_PENDING = "pending_ask"
SEC_CONFIRMED = "confirmed_slots"
SEC_ASSUMED = "assumed_defaults"
SEC_ACTIVE = "active_trip"
SEC_PREV = "previous_short_answer"
SEC_MEMORY = "memory"
SEC_FACT = "fact_reference"

_HEADERS: dict[str, str] = {
    SEC_CONFIRMED: "【当前已确认槽位】",
    SEC_ASSUMED: "【默认假设（非用户确认）】",
    SEC_PENDING: "【当前等待回答的问题】",
    SEC_ACTIVE: "【当前活动对象】",
    SEC_PREV: "【上一轮用户短答】",
    SEC_MEMORY: "【历史偏好参考（仅作参考，不作为行程事实）】",
    SEC_FACT: "【本轮相关行程事实】",
    SEC_USER_INPUT: "【本轮用户输入】",
}

#: prompt 里的段顺序（与需求文档给出的固定格式一致）。
SECTION_ORDER: tuple[str, ...] = (
    SEC_CONFIRMED, SEC_ASSUMED, SEC_PENDING, SEC_ACTIVE,
    SEC_PREV, SEC_MEMORY, SEC_FACT, SEC_USER_INPUT,
)

#: 裁剪顺序：从低优先级开始。P0/P1/P2 不在其中，永不裁。
DROP_ORDER: tuple[str, ...] = (SEC_FACT, SEC_MEMORY, SEC_PREV, SEC_ACTIVE)

#: 永不裁剪的段。
MANDATORY: frozenset[str] = frozenset({
    SEC_USER_INPUT, SEC_PENDING, SEC_CONFIRMED, SEC_ASSUMED,
})

# ---------------- 常量 ----------------

#: 上一轮短答的长度上限（与 fsm._FASTPATH_MAX_CHARS 同口径）。
_SHORT_ANSWER_MAX_CHARS = 24

#: 单条记忆的字符上限。
_MEMORY_ITEM_MAX_CHARS = 120

#: 单日 plan 摘要的字符上限。
_FACT_MAX_CHARS = 300

#: 已确认槽位的固定列出口径（顺序即渲染顺序）。
_CONFIRMED_FIELDS: tuple[str, ...] = (
    "destination", "origin", "days", "party", "budget_cny", "start_date",
    "start_time", "lodging_area", "meal_pref", "rhythm", "diet",
    "interests", "must_visit",
)

#: 允许「默认假设」的槽位（顺序即渲染顺序）。
_ASSUMED_FIELDS: tuple[str, ...] = (
    "start_date", "start_time", "budget_cny", "rhythm",
    "destination", "lodging_area", "meal_pref",
)

_SLOT_LABELS: dict[str, str] = {
    "destination": "目的地", "origin": "出发地", "days": "天数", "party": "同行人",
    "budget_cny": "预算", "start_date": "出发日期", "start_time": "出发时间",
    "lodging_area": "住宿区域", "meal_pref": "用餐偏好", "rhythm": "节奏",
    "diet": "忌口", "interests": "兴趣", "must_visit": "必去点位",
}

#: 记忆里「行程参数摘要」的特征（chat.py 落库的自动摘要长这样，必须过滤）。
_TRIP_PARAM_RE = re.compile(r"出发地[:：]|天数[:：]|同行[:：]")

#: 偏好类记忆的特征词/标签。
_PREF_TAGS: frozenset[str] = frozenset({
    "diet", "food", "meal", "interests", "interest", "rhythm",
    "strength", "lodging", "preference", "pref",
})
_PREF_KEYWORDS = re.compile(
    r"忌口|不吃|素食|清真|口味|饮食|兴趣|偏好|喜欢|节奏|强度|住宿|酒店|"
    r"diet|interest|rhythm|lodging|food",
    re.IGNORECASE,
)

#: 只有用户明确「问某天 / 改某天 / 看某个点 / 为什么这么排」时才带 plan 摘要。
_FACT_TRIGGER = re.compile(
    r"第\s*[一二三四五\d]\s*天|改.*天|换.*天|看.*(点|景点)|为什么|为何|怎么排|"
    r"day\s*\d|ngày\s*thứ|tại\s*sao",
    re.IGNORECASE,
)
_DAY_INDEX_RE = re.compile(r"第\s*([一二三四五\d])\s*天|day\s*(\d)|ngày\s*thứ\s*(\d)", re.IGNORECASE)
_CN_NUM = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5}

_LOCALES: tuple[Locale, ...] = ("zh-CN", "en", "vi-VN", "th-TH")


# ---------------- 输出契约 ----------------

@dataclass(frozen=True)
class ExtractPromptBundle:
    """一次抽取的上下文构造结果。

    只有 `prompt` 会被传给 `run_extract()`；其余字段仅供测试、日志与审计，
    **绝不拼进 prompt**（否则等于把内部诊断信息喂给模型）。
    """

    prompt: str
    included_sections: tuple[str, ...]
    omitted_sections: tuple[str, ...]
    estimated_chars: int
    #: 快速通道命中标记：命中时调用方根本不会构造 prompt（见 fsm 的 `_looks_like_slot_answer`），
    #: 因此生产路径恒为 False，仅供测试断言「短答没有走上下文构造」。
    used_fast_path: bool = False
    #: P0 本身超出预算、无法在预算内构造 prompt：调用方应改走规则抽取兜底。
    used_fallback: bool = False


# ---------------- 最近一次构造结果（供审计读取，不进 prompt） ----------------

_LAST_BUNDLE: ExtractPromptBundle | None = None


def record_bundle(bundle: ExtractPromptBundle) -> None:
    global _LAST_BUNDLE
    _LAST_BUNDLE = bundle


def last_bundle() -> ExtractPromptBundle | None:
    """最近一次构造的 bundle（`services/chat.py` 写 agent_trace 时读取）。"""
    return _LAST_BUNDLE


def reset_bundle() -> None:
    global _LAST_BUNDLE
    _LAST_BUNDLE = None


# ---------------- 主入口 ----------------

def build_extract_prompt(
    *,
    db: Session | None,
    conv: Any,
    base_slots: SlotsIn | None,
    text: str,
    pending_ask: str | None,
    locale: str,
    memory_service: MemoryService | None = None,
) -> ExtractPromptBundle:
    """按 P0→P6 收集并确定性裁剪，产出抽取 prompt。

    纯同步、无网络、无额外 LLM 调用；所有 DB 访问都在内部 try/except 里，
    取不到就整段省略（宁可少给信息，也不让抽取因上下文构造失败而失败）。

    `memory_service` 是可选的注入点：FSM 传入自己持有的 `MemoryService`，
    让记忆召回仍走同一条接线（不额外新建实例）；单测可省略。
    """
    budget, mem_limit, prev_limit = _limits()
    slots = _resolve_slots(base_slots, conv, locale)
    raw = _slots_map(conv)
    confirmed = _str_set(raw.get("_confirmed"))
    assumed = _str_set(raw.get("_assumed"))

    bodies: dict[str, str] = {}

    # P0：本轮用户输入（原文，永不截断）
    bodies[SEC_USER_INPUT] = str(text or "")

    # P1：当前等待回答的问题（最多 1 个，不带选项）
    pending_body = _pending_section(pending_ask)
    if pending_body:
        bodies[SEC_PENDING] = pending_body

    # P2：已确认槽位 / 默认假设（分开标注，不混在一起）
    confirmed_body = _confirmed_section(slots, confirmed)
    if confirmed_body:
        bodies[SEC_CONFIRMED] = confirmed_body
    assumed_body = _assumed_section(slots, confirmed, assumed)
    if assumed_body:
        bodies[SEC_ASSUMED] = assumed_body

    # P3：当前活动对象
    active_body = _active_section(conv, slots)
    if active_body:
        bodies[SEC_ACTIVE] = active_body

    # P4：上一轮用户短答（仅追问场景、且上轮是短答）
    prev_body = _previous_section(db, conv, text, pending_ask, prev_limit)
    if prev_body:
        bodies[SEC_PREV] = prev_body

    # P5：历史偏好（最多 2 条，每条 ≤120 字，过滤行程参数摘要）
    memory_body = _memory_section(db, conv, mem_limit, memory_service)
    if memory_body:
        bodies[SEC_MEMORY] = memory_body

    # P6：必要事实引用（仅用户明确问某天/某点/为什么时）
    fact_body = _fact_section(db, conv, text)
    if fact_body:
        bodies[SEC_FACT] = fact_body

    kept = set(bodies)
    omitted: list[str] = []
    used_fallback = False

    while True:
        prompt = _assemble(bodies, kept)
        if len(prompt) <= budget:
            break
        victim = next((name for name in DROP_ORDER if name in kept), None)
        if victim is None:
            # 只剩 P0/P1/P2 仍超预算：不截断用户话，交给调用方走规则兜底。
            used_fallback = True
            logger.warning(
                "extract_context_overflow",
                extra={"extra_fields": {"budget": budget, "chars": len(prompt)}},
            )
            break
        kept.discard(victim)
        omitted.append(victim)

    return ExtractPromptBundle(
        prompt=prompt,
        included_sections=tuple(name for name in SECTION_ORDER if name in kept),
        omitted_sections=tuple(omitted),
        estimated_chars=len(prompt),
        used_fast_path=False,
        used_fallback=used_fallback,
    )


# ---------------- 各段收集 ----------------

def _pending_section(pending_ask: str | None) -> str:
    """P1：只给字段名 + 问句 key，不给选项列表。"""
    slot = str(pending_ask or "").strip()
    if not slot:
        return ""
    label = _SLOT_LABELS.get(slot)
    head = f"当前正在等待用户回答：{slot}（{label}）" if label else f"当前正在等待用户回答：{slot}"
    return f"{head}\n问句 key：ask.{slot}"


def _confirmed_section(slots: SlotsIn, confirmed: set[str]) -> str:
    """P2 之一：只列 confirmed 中且非空的字段。"""
    lines: list[str] = []
    for name in _CONFIRMED_FIELDS:
        if name not in confirmed:
            continue
        value = _slot_value(name, slots)
        if value:
            lines.append(f"- {name}（{_SLOT_LABELS[name]}）：{value}")
    return "\n".join(lines)


def _assumed_section(slots: SlotsIn, confirmed: set[str], assumed: set[str]) -> str:
    """P2 之二：默认假设单独成段，绝不混进「已确认」。"""
    defaults = set(slot_policy.assumed_slots(slots, confirmed, assumed=assumed))
    pairs: list[str] = []
    for name in _ASSUMED_FIELDS:
        if name in confirmed:
            continue
        if name not in assumed and name not in defaults:
            continue
        value = _slot_value(name, slots, default=True)
        if value:
            pairs.append(f"{name}={value}")
    if not pairs:
        return ""
    return "默认假设：" + "，".join(pairs)


def _active_section(conv: Any, slots: SlotsIn) -> str:
    """P3：当前活动对象——只列城市 / 住宿区域 / source_message_id。

    刻意**不**列完整 provenance（participants、clauses、confidence 等）：
    模型只需要知道「这一轮在说哪个对象」，不需要也不该理解内部判定细节。
    `source_message_id` 只作「这是当前对象」的标记，不要求模型解析它。
    """
    raw = _slots_map(conv)
    trip = raw.get("_active_trip")
    if not isinstance(trip, dict):
        trip = raw.get("_trip_decision")
    if not isinstance(trip, dict):
        return ""
    city = str(trip.get("target") or trip.get("city") or "").strip()
    if not city and slots.destination:
        city = str(slots.destination[0])
    parts: list[str] = []
    if city:
        parts.append(f"当前城市：{city}")
    if slots.lodging_area:
        parts.append(f"当前住宿区域：{slots.lodging_area}")
    src = trip.get("source_message_id")
    if src is not None:
        parts.append(f"source_message_id：{src}")
    return "；".join(parts)


def _previous_section(db: Session | None, conv: Any, text: str,
                      pending_ask: str | None, limit: int) -> str:
    """P4：仅「当前轮在回答追问」且「上一轮是短答」时注入，最多 1 条。"""
    if not pending_ask or limit <= 0:
        return ""
    texts = _recent_user_texts(db, conv, limit + 1)
    current = (text or "").strip()
    previous = next((t for t in texts if t.strip() and t.strip() != current), None)
    if not previous:
        return ""
    previous = previous.strip()
    if len(previous) > _SHORT_ANSWER_MAX_CHARS:
        return ""
    return f"上一轮用户短答：{previous}"


def _memory_section(db: Session | None, conv: Any, limit: int,
                    memory_service: MemoryService | None = None) -> str:
    """P5：最多 `limit` 条偏好类记忆，每条截断到 120 字。

    2026-12-19 改造：改走结构化记忆（`memory_tools`）——四类记忆各带标签与
    「明说/推断」标记，比旧的裸字符串信息量大，且**推断项会显式标出来**，
    让模型知道哪条是用户说的、哪条是猜的。
    """
    if limit <= 0:
        return ""
    items = _recall_memory_items(db, conv, limit, memory_service)
    lines: list[str] = []
    for item in items:
        # 新结构：memory_tools 的 MemoryItem.as_dict() 带 value/kind/stated_or_inferred
        value = str(item.get("value") or "").strip()
        if value:
            label = {
                "explicit_pref": "偏好",
                "constraint": "约束",
                "rejected": "否决过",
                "goal": "目标",
            }.get(str(item.get("kind") or ""), "偏好")
            marker = "" if str(item.get("stated_or_inferred") or "stated") == "stated" else "（推断）"
            lines.append(f"- [{label}{marker}] {_clip(value, _MEMORY_ITEM_MAX_CHARS)}")
            if len(lines) >= limit:
                break
            continue
        # 老结构兜底：content_md 纯文本
        content = _clip(str(item.get("content_md") or "").strip(), _MEMORY_ITEM_MAX_CHARS)
        if not content or not _is_preference(item, content):
            continue
        lines.append(f"- {content}")
        if len(lines) >= limit:
            break
    return "\n".join(lines)


def _fact_section(db: Session | None, conv: Any, text: str) -> str:
    """P6：只在用户明确问某天/某点/为什么时带单日摘要（≤300 字）。"""
    if not _FACT_TRIGGER.search(text or ""):
        return ""
    return _day_plan_summary(db, conv, text)


# ---------------- 数据来源（可注入，便于单测） ----------------

def _recent_user_texts(db: Session | None, conv: Any, limit: int) -> list[str]:
    """最近的用户输入（**新→旧**），供 P4 取「上一轮短答」。

    当前轮的用户消息在 `services/chat.py` 里已先落库，所以这里可能读到本轮原文；
    调用方按文本相等把它跳过（见 `_previous_section`）。
    """
    if db is None or conv is None or limit <= 0:
        return []
    conv_id = getattr(conv, "id", None)
    if conv_id is None:
        return []
    try:
        rows = (
            db.query(Message)
            .filter(Message.conversation_id == conv_id, Message.role == "user")
            .order_by(Message.id.desc())
            .limit(limit)
            .all()
        )
    except Exception:  # 老库/无表/桩件：少给一段，不影响抽取
        return []
    out: list[str] = []
    for row in rows:
        content = getattr(row, "content_json", None) or {}
        value = str(content.get("text") or "").strip()
        if value:
            out.append(value)
    return out


def _recall_memory_items(db: Session | None, conv: Any, limit: int,
                         memory_service: MemoryService | None = None) -> list[dict]:
    """长期记忆召回。多取几倍再过滤，避免「行程参数摘要」把 2 个名额占满。"""
    if db is None or conv is None or limit <= 0:
        return []
    user_id = getattr(conv, "user_id", None)
    if user_id is None:
        return []
    try:
        service = memory_service or MemoryService()
        return service.recall(db, user_id, keywords=[], limit=min(10, max(limit, limit * 3)))
    except Exception:
        return []


def _day_plan_summary(db: Session | None, conv: Any, text: str) -> str:
    """单日 plan 摘要（只到「第N天 + 点位名」级别，绝不带完整 plan_json）。"""
    raw = _slots_map(conv)
    itinerary_id = raw.get("itinerary_id")
    if db is None or itinerary_id is None:
        return ""
    try:
        itinerary = db.get(Itinerary, int(itinerary_id))
    except Exception:
        return ""
    plan = getattr(itinerary, "plan_json", None) if itinerary is not None else None
    days = plan.get("days") if isinstance(plan, dict) else None
    if not isinstance(days, list) or not days:
        return ""
    index = _day_index(text) or 1
    day = next(
        (d for d in days if isinstance(d, dict) and int(d.get("day_index") or 0) == index),
        days[0],
    )
    if not isinstance(day, dict):
        return ""
    names = [
        str(stop.get("name_zh") or stop.get("name") or "").strip()
        for stop in (day.get("stops") or [])
        if isinstance(stop, dict)
    ]
    names = [n for n in names if n]
    if not names:
        return ""
    head = f"第{index}天（{day.get('date') or ''}）"
    window = ""
    if day.get("start_time") or day.get("end_time"):
        window = f" {day.get('start_time') or ''}-{day.get('end_time') or ''}"
    return _clip(f"{head}{window}：{' → '.join(names)}", _FACT_MAX_CHARS)


# ---------------- 工具函数 ----------------

def _limits() -> tuple[int, int, int]:
    """读取上下文预算（默认保守：2500 字符 / 2 条记忆 / 1 轮短答）。"""
    settings = get_settings()
    budget = int(getattr(settings, "extract_context_max_chars", 2500) or 2500)
    memory = int(getattr(settings, "extract_memory_max_items", 2) or 0)
    previous = int(getattr(settings, "extract_previous_turns", 1) or 0)
    return max(1, budget), max(0, memory), max(0, previous)


def _assemble(bodies: dict[str, str], kept: set[str]) -> str:
    parts = [_PROMPT_PREFIX]
    for name in SECTION_ORDER:
        if name not in kept or name not in bodies:
            continue
        parts.append(f"{_HEADERS[name]}\n{bodies[name]}")
    return "\n\n".join(parts)


def _resolve_slots(base_slots: SlotsIn | None, conv: Any, locale: str) -> SlotsIn:
    """确定本轮基线槽位：显式传入优先，其次会话快照，最后空槽位。"""
    if isinstance(base_slots, SlotsIn):
        return base_slots
    raw = _slots_map(conv)
    if raw:
        try:
            return SlotsIn(**{k: v for k, v in raw.items() if not str(k).startswith("_")})
        except Exception:
            pass
    # 显式收窄成 Locale：`locale in _LOCALES` 只做成员判断，
    # mypy 不会因此把 str 收窄成 Literal，需要 next() 取出字面量类型。
    safe_locale: Locale = next((x for x in _LOCALES if x == locale), "vi-VN")
    return SlotsIn(locale=safe_locale)


def _slots_map(conv: Any) -> dict:
    raw = getattr(conv, "slots", None) if conv is not None else {}
    return raw if isinstance(raw, dict) else {}


def _str_set(value: Any) -> set[str]:
    if not isinstance(value, (list, tuple, set, frozenset)):
        return set()
    return {str(x) for x in value}


def _slot_value(name: str, slots: SlotsIn, *, default: bool = False) -> str:
    """槽位 → 一行可读文本。空值返回空串（调用方据此跳过）。"""
    if name == "days":
        return str(slots.days)
    if name == "origin":
        origin = slots.origin
        if origin is None:
            return ""
        return str(origin.name_zh or origin.name or "")
    if name == "party":
        party = slots.party
        return f"成人 {party.adults} / 老人 {party.elders} / 儿童 {party.children}"
    if name == "budget_cny":
        if slots.budget_cny is None:
            return "不约束" if default else ""
        return f"{int(slots.budget_cny)} 元"
    if name == "destination":
        if not slots.destination:
            return "不限定" if default else ""
        return "、".join(str(x) for x in slots.destination)
    if name == "lodging_area":
        return str(slots.lodging_area or ("不限定" if default else ""))
    if name == "meal_pref":
        if not slots.meal_pref:
            return "不限定" if default else ""
        return "、".join(str(x) for x in slots.meal_pref)
    if name == "start_date":
        return str(slots.start_date or ("今天" if default else ""))
    if name == "start_time":
        return str(slots.start_time or "")
    if name == "rhythm":
        return str(slots.rhythm or "")
    if name == "diet":
        return "、".join(str(x) for x in slots.diet)
    if name == "interests":
        return "、".join(str(x) for x in slots.interests)
    if name == "must_visit":
        return "、".join(str(x) for x in slots.must_visit)
    return ""


def _is_preference(item: dict, content: str) -> bool:
    """只保留 diet / interests / rhythm / strength / lodging 类偏好。

    行程参数摘要（出发地/天数/同行人）必须丢弃——那是「旧信息」，不是偏好，
    留在抽取上下文里会诱导模型把上一版的行程参数当成本轮输入。
    """
    tags = {str(t).lower() for t in (item.get("tags") or [])}
    if tags & _PREF_TAGS:
        return True
    if _TRIP_PARAM_RE.search(content):
        return False
    return bool(_PREF_KEYWORDS.search(content))


def _clip(text: str, limit: int) -> str:
    """按字符截断（含省略号在内不超过 `limit`）。"""
    if limit <= 0:
        return ""
    if len(text) <= limit:
        return text
    return text[: limit - 1] + "…"


def _day_index(text: str) -> int | None:
    match = _DAY_INDEX_RE.search(text or "")
    if match is None:
        return None
    raw = next((g for g in match.groups() if g), "")
    if raw.isdigit():
        return int(raw)
    return _CN_NUM.get(raw)
