"""意图路由（落地设计 §5，蓝图 §5）。

五类意图：itinerary_plan / itinerary_adjust / fact_query / general_chat / confirmation。
规则先行、LLM 兜底、低置信澄清、拒绝词结算（对齐 dsa 的 DECLINE_PATTERN）。

判定按序裁决（蓝图 §5）：
1. 拒绝词结算 → confirmation，作废上轮待确认任务；
2. 依赖账户/已存行程数据 → itinerary_adjust；
3. 只需报事实点 → fact_query（执行端直接返回 facts[]，禁止模型自由发挥数字）；
4. 主对象是具体目的地行程 → itinerary_plan / itinerary_adjust；
5. 低置信 ≠ 闲聊：低于阈值触发澄清，不静默走闲聊；
6. 无信号寒暄放行；有意图信号但对象未解 → 澄清，不作为闲聊黑洞。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from app.core.config import get_settings


INTENTS = ("itinerary_plan", "itinerary_adjust", "fact_query", "general_chat", "confirmation")

# 拒绝词结算模式（对齐 dsa DECLINE_PATTERN，蓝图 §5）
DECLINE_PATTERN = [
    r"不用了", r"不用了啦", r"算了", r"算了算了", r"取消", r"换一个", r"别排了", r"不要了",
]

# 调整类信号（依赖账户/已存行程数据）
ADJUST_SIGNALS = [
    r"把第.{1,3}天", r"换成", r"改看", r"改天数", r"改成.{1,3}天", r"锁定", r"解锁",
    r"去掉", r"删除", r"增加.{0,4}点", r"加上", r"换个",
]

# 事实查询信号（价格/时间/地点）
FACT_SIGNALS = [
    r"多少钱", r"票价", r"价格", r"几点", r"开放", r"营业", r"关门", r"开门",
    r"门票", r"末班", r"首班", r"班车", r"怎么去", r"怎么走", r"在哪里",
    r"多少钱一人", r"有没有.{0,6}(票|服务|人员)",
]

# 规划类信号（主对象是具体目的地行程）
PLAN_SIGNALS = [
    r"行程", r"安排", r"规划", r"怎么玩", r"怎么玩", r"两天", r"三天", r"一天",
    r"两天一晚", r"行程单", r"计划.{0,4}天",
]


@dataclass
class IntentResult:
    intent: str
    confidence: float
    needs_clarify: bool = False
    payload: dict[str, Any] = field(default_factory=dict)

    @property
    def declined(self) -> bool:
        return self.intent == "confirmation" and self.payload.get("declined", False)


class IntentRouter:
    """规则先行的意图分类器。"""

    def __init__(self, clarify_threshold: float | None = None) -> None:
        s = get_settings()
        self.clarify_threshold = clarify_threshold or s.locale_retry_confidence

    def resolve(self, text: str, snapshot: Any = None, llm_call=None) -> IntentResult:
        """按序裁决意图。低置信时可选调 LLM 兜底。"""
        text = (text or "").strip()
        if not text:
            return IntentResult("general_chat", 0.3, needs_clarify=False)

        # 1. 拒绝词结算
        dec = self._check_decline(text)
        if dec:
            return IntentResult("confirmation", 0.95, payload={"declined": True, "task_cleared": True})

        # 2. 调整类（依赖已存行程数据）
        if self._any(ADJUST_SIGNALS, text) and self._has_existing_itinerary(snapshot):
            return IntentResult("itinerary_adjust", 0.9)

        # 3. 事实查询（只需报事实点）
        if self._any(FACT_SIGNALS, text) and not self._any(PLAN_SIGNALS, text):
            return IntentResult("fact_query", 0.85)

        # 4. 规划类（主对象是具体目的地行程）
        if self._any(PLAN_SIGNALS, text):
            return IntentResult("itinerary_plan", 0.85)

        # 5/6. 低置信：有意图信号但对象未解 → 澄清；无信号寒暄放行
        signals = self._signal_count(text)
        if signals > 0 and llm_call is not None:
            # 规则置信不足，调 LLM 兜底
            try:
                result = llm_call(text)
                if isinstance(result, dict) and result.get("intent") in INTENTS:
                    conf = float(result.get("confidence", 0.5))
                    return IntentResult(result["intent"], conf, needs_clarify=conf < self.clarify_threshold)
            except Exception:
                pass
        if signals == 0:
            return IntentResult("general_chat", 0.6)
        return IntentResult("general_chat", 0.5, needs_clarify=True)

    # -- 规则辅助 --

    def _check_decline(self, text: str) -> bool:
        """全部片段为完整拒绝形才结算（对齐 dsa）。"""
        matched = any(re.search(p, text) for p in DECLINE_PATTERN)
        if not matched:
            return False
        # 拒绝词构成整句的主要成分（短句、无新需求词）
        new_demand = re.search(r"行程|安排|规划|怎么|几天|预算", text)
        return not new_demand or len(text) <= 12

    def _any(self, patterns: list[str], text: str) -> bool:
        return any(re.search(p, text) for p in patterns)

    def _signal_count(self, text: str) -> int:
        return sum(1 for group in (ADJUST_SIGNALS, FACT_SIGNALS, PLAN_SIGNALS) if self._any(group, text))

    def _has_existing_itinerary(self, snapshot: Any) -> bool:
        """判断会话是否已有行程（用于调整类判定）。兼容快照对象与轻量对象。"""
        if snapshot is None:
            return False
        itinerary_id = getattr(snapshot, "itinerary_id", None)
        if itinerary_id is not None:
            return True
        slots = getattr(snapshot, "slots", None)
        if isinstance(slots, dict) and slots.get("itinerary_id") is not None:
            return True
        return False


_ = Any
