"""依赖追问判定：什么时候该问（产品化改造 任务3）。

原则（产品化提示词 §任务3）
--------------------------
追问只在两类情况发生，其余一律不打扰用户：

1. **缺失会阻塞求解或显著改变结果**的字段：
   - 日期：说了"下午三点出发"却没说哪天 → 排程结果直接不同，必须问；
   - 出发地：无默认值（铁律），缺了排不了；
   - 体力/行动能力：说了"带老人"但没说能走多远 → 影响步行上限与点位选择。
2. **存在冲突或指代不明**：
   - 出发地与目的地同城（"从桂林去桂林"）；
   - 说了"那边/它"但上下文无地点。

反过来，**能从会话槽位或记忆推断的一律不问**（记忆里已有"带老人"就不再问同行人类型）。

与既有机制的关系
----------------
- 本模块只做**判定**（要不要问、问什么），不负责发事件；
- 实际追问仍走 `fsm._ask_or_wait`（复用既有 `ask` 事件与轮次语义）；
- `slot_policy.missing_slots` 管"必填缺哪些"，本模块管"该不该为此打扰用户"。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

#: 追问原因码（进 trace，便于观测与回归）。
REASON_MISSING_DATE = "missing_date"
REASON_MISSING_ORIGIN = "missing_origin"
REASON_MISSING_ABILITY = "missing_ability"
REASON_SAME_CITY = "origin_equals_destination"
REASON_AMBIGUOUS_REF = "ambiguous_reference"

#: 说了"出发时间/出发"但没说日期 → 必须问日期。
_TIME_ONLY_RE = re.compile(
    r"(\d{1,2}\s*[点:：]\s*\d{0,2}|上午|下午|早上|晚上|中午|凌晨)"
    r".{0,10}(出发|走|动身|出发时间)"
    r"|(出发|走|动身).{0,10}(\d{1,2}\s*[点:：]|上午|下午|早上|晚上)"
)

#: 明确给了日期的信号（有这些就不用再问日期）。
_DATE_GIVEN_RE = re.compile(
    r"\d{4}-\d{1,2}-\d{1,2}"                       # 2026-12-20
    r"|\d{1,2}\s*月\s*\d{1,2}\s*[日号]"             # 12月20日
    r"|今天|明天|后天|大后天|下周[一二三四五六日天]|这周[一二三四五六日天]"
    r"|today|tomorrow|next\s+(monday|tuesday|wednesday|thursday|friday|saturday|sunday)"
    r"|hôm nay|ngày mai|ngày mốt|tuần sau"
    r"|วันนี้|พรุ่งนี้|มะรืนนี้|สัปดาห์หน้า"
)

#: 提到老人/儿童/行动能力受限，但没说"能走多远/是否需要无障碍"。
_ABILITY_SIGNAL_RE = re.compile(
    r"带老人|带爸妈|和父母|带小孩|带孩子|带娃|亲子|孕妇|行动不便|腿脚|轮椅"
    r"|elderly|senior|with\s+(my\s+)?parents|kids|children|pregnant|wheelchair"
    r"|người già|bố mẹ|trẻ em|mang thai|xe lăn"
    r"|ผู้สูงอายุ|พ่อแม่|เด็ก|ตั้งครรภ์|รถเข็น"
)

#: 已说明行动能力/无障碍需求的信号（有这些就不用再问）。
_ABILITY_GIVEN_RE = re.compile(
    r"能走|走不了|走不远|走不动|走\s*\d+\s*(分钟|小时|公里)"
    r"|无障碍|轮椅|需要休息|要午休|体力(好|差|一般)"
    r"|can\s+walk|wheelchair|accessible|rest\s+often"
    r"|đi bộ|xe lăn|nghỉ ngơi"
    r"|เดินได้|รถเข็น|พัก"
)

#: 指代词（说"那边/它"时必须有上下文地点）。
_ANAPHORA_RE = re.compile(r"那边|那儿|那里|它那边|那个地方|那边怎么样|there|that place|chỗ đó|ที่นั่น")

#: 同城冲突：出发地与目的地写成同一个城市名（"从桂林去桂林"）。
#: 城市名后必须紧跟"玩/出发/旅游"或句末，避免把「桂林玩」整体当成城市名。
_SAME_CITY_RE = re.compile(
    r"从\s*([\u4e00-\u9fff]{2,6}?)\s*(?:出发)?\s*(?:去|到)\s*"
    r"([\u4e00-\u9fff]{2,6}?)(?=[玩游逛旅\s，,。.]|$)"
)


@dataclass
class ClarifyDecision:
    """是否追问的判定结果。"""

    should_ask: bool = False
    slot: str = ""
    reason: str = ""
    question_key: str = ""
    #: 供日志/测试的补充说明
    notes: list[str] = field(default_factory=list)

    def as_trace(self) -> dict[str, Any]:
        return {"kind": "clarify", "ask": self.should_ask, "slot": self.slot,
                "reason": self.reason, "notes": self.notes}


def _has_date(text: str, slots: dict[str, Any] | None,
              assumed_fields: Any = None) -> bool:
    """是否已确定出发日期。

    **2026-12-20 修真实缺陷**：原先只判断 `slots.start_date` 是否有值，
    但 `start_date` 缺失时会被**默认填成今天**（见 `slot_policy.DEFAULTS`）。
    于是用户说「下午三点出发」（没说哪天）时，`start_date` 已有值 →
    判定"日期已知" → **不追问** → 用户永远没机会说明是哪天。

    正确判据（任一）：
    1. 原话里明说日期（最可靠）；
    2. `_confirmed` 含 start_date（用户点过/明确答过）；
    3. 有值且**不在 `assumed_fields` 里**（不是系统默认填的）。

    Args:
        text: 用户原话。
        slots: 槽位字典。
        assumed_fields: 本轮"用了默认值"的字段集合（`slot_policy.assumed_slots` 结果）。
    """
    src = text or ""
    if _DATE_GIVEN_RE.search(src):
        return True
    if not slots:
        return False
    confirmed = slots.get("_confirmed") or []
    if "start_date" in confirmed:
        return True
    has_value = bool(slots.get("start_date"))
    if not has_value:
        return False
    # 有值：要区分"用户给的"和"系统默认填的"
    assumed = set(slots.get("_assumed") or [])
    if assumed_fields:
        try:
            assumed |= set(assumed_fields)
        except TypeError:
            pass
    # `start_date` 在 assumed 里 = 系统默认填的 → 仍需追问
    return "start_date" not in assumed


def _has_ability(text: str, slots: dict[str, Any] | None) -> bool:
    """是否已说明行动能力/无障碍需求（原话或槽位）。"""
    if slots:
        # 槽位里有明确的人数结构（老人/儿童 >0）只说明"有"，不说明"能力"
        party = slots.get("party") or {}
        try:
            if int(party.get("elders") or 0) > 0 or int(party.get("children") or 0) > 0:
                # 有老人/儿童但没说明能力 → 仍需问
                pass
        except (TypeError, ValueError):
            pass
        if slots.get("strength") in ("weak", "normal"):
            return True
    return bool(_ABILITY_GIVEN_RE.search(text or ""))


def _same_city_conflict(text: str, slots: dict[str, Any] | None) -> str:
    """检测"从 X 去 X"同城冲突，返回城市名（无冲突返回空）。"""
    m = _SAME_CITY_RE.search(text or "")
    if m:
        a, b = m.group(1), m.group(2)
        # 去后缀后比较（桂林 vs 桂林市）
        def base(s: str) -> str:
            for suf in ("市", "县", "区"):
                if s.endswith(suf) and len(s) > len(suf):
                    return s[: -len(suf)]
            return s
        if base(a) and base(a) == base(b):
            return base(a)
    return ""


def needs_clarify(
    text: str,
    *,
    slots: dict[str, Any] | None = None,
    memories: str = "",
    has_context_place: bool = False,
    pending_ask: str | None = None,
    assumed_fields: Any = None,
) -> ClarifyDecision:
    """判定这一轮是否需要先追问（产品化提示词 §任务3 第 1、2 条）。

    Args:
        text: 用户原话。
        slots: 当前会话槽位（dict 形式）。
        memories: 已注入的历史偏好文本（含"带老人"等约束）。
        has_context_place: 上下文里是否已有可指代的地点。
        pending_ask: 当前正在等用户回答的槽位（不重复问同一个）。
        assumed_fields: 本轮"用了默认值"的字段（`slot_policy.assumed_slots` 结果）。
            用于区分"用户说了日期"与"系统默认填了今天"——后者仍需追问。

    Returns:
        `ClarifyDecision`：要问就 `should_ask=True` 且带 `slot/question_key/reason`。
    """
    src = (text or "").strip()
    decision = ClarifyDecision()
    if not src:
        return decision

    # ---- 1. 缺日期：说了时间没说哪天 ----
    if _TIME_ONLY_RE.search(src) and not _has_date(src, slots, assumed_fields):
        if pending_ask != "start_date":
            return ClarifyDecision(
                should_ask=True, slot="start_date", reason=REASON_MISSING_DATE,
                question_key="ask.start_date",
                notes=["用户给了出发时间但没说日期"],
            )
        decision.notes.append("已在等日期回答，不重复问")

    # ---- 2. 缺行动能力：说了带老人/小孩但没说能走多远 ----
    if _ABILITY_SIGNAL_RE.search(src) and not _has_ability(src, slots):
        if pending_ask != "strength":
            return ClarifyDecision(
                should_ask=True, slot="strength", reason=REASON_MISSING_ABILITY,
                question_key="ask.strength",
                notes=["用户提到老人/儿童，但没说行动能力或无障碍需求"],
            )
        decision.notes.append("已在等行动能力回答，不重复问")

    # ---- 3. 同城冲突 ----
    city = _same_city_conflict(src, slots)
    if city:
        return ClarifyDecision(
            should_ask=True, slot="destination", reason=REASON_SAME_CITY,
            question_key="clarify.trip.compare",
            notes=[f"出发地与目的地同为 {city}"],
        )

    # ---- 4. 指代不明：说"那边/它"但上下文无地点 ----
    if _ANAPHORA_RE.search(src) and not has_context_place:
        return ClarifyDecision(
            should_ask=True, slot="destination", reason=REASON_AMBIGUOUS_REF,
            question_key="clarify.trip.ambiguous",
            notes=["用户用了指代词，但上下文没有可指代的地点"],
        )

    # ---- 5. 记忆已覆盖的不问 ----
    # 记忆里已有"带老人"→ 不再问同行人类型（但仍可能问行动能力，见第 2 条）
    if memories and "老人" in memories and pending_ask == "party":
        decision.notes.append("记忆已有'带老人'，不再问同行人")

    return decision


def infer_from_memory(memories: str, slot: str) -> Any:
    """从记忆推断某个槽位的值（能推断就不问）。

    只做**高置信**推断，推不出返回 None：
    - `rhythm`：记忆有"慢节奏" → relaxed；有"紧凑" → intensive；
    - `party`：记忆有"老人" → elders>=1；有"小孩/儿童" → children>=1；
    - `diet`：记忆有"不吃辣" → ["no_spicy"]。
    - `strength`：记忆有"行动不便/行动能力受限/无障碍/轮椅/需午休" → weak
      （追问「老人能走多远」时若记忆已写明受限，就不该再问一遍）。
    """
    mem = (memories or "").strip()
    if not mem:
        return None
    if slot == "rhythm":
        if "慢节奏" in mem:
            return "relaxed"
        if "紧凑" in mem:
            return "intensive"
        return None
    if slot == "party":
        party = {"adults": 1, "elders": 0, "children": 0}
        hit = False
        if "老人" in mem:
            party["elders"] = 1
            hit = True
        if "儿童" in mem or "小孩" in mem:
            party["children"] = 1
            hit = True
        return party if hit else None
    if slot == "diet":
        diets: list[str] = []
        if "不吃辣" in mem:
            diets.append("no_spicy")
        if "素食" in mem:
            diets.append("vegetarian")
        if "不吃海鲜" in mem:
            diets.append("no_seafood")
        return diets or None
    if slot == "strength":
        if re.search(r"行动不便|行动能力受限|轮椅|无障碍|腿脚|走不远|需要休息|要午休|需要午休", mem):
            return "weak"
        return None
    return None
