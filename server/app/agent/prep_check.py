"""出行准备建议的硬验收（产品化改造 任务2）。

产品化提示词 §任务2 第 3 条硬验收：
- 答案必须**至少引用 1 条记忆 + 1 条工具/台账事实**；
- 禁止「注意安全、保持礼貌、提前规划」这类通用空话；
- 一个「准备什么」问题至少落到 **3 件可执行事项**。

本模块把这三条做成**确定性检查**，而不是靠提示词自觉——检查结果进 trace，
供回归测试与线上观测使用（不改变 SSE 事件、不阻断回答）。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

#: 通用空话黑名单（命中即视为"不是建议"）。
EMPTY_PHRASES: tuple[str, ...] = (
    "注意安全", "保持礼貌", "提前规划", "做好准备", "带好证件",
    "注意防晒", "多喝水", "穿舒适的鞋", "保持愉快", "祝旅途愉快",
    "be safe", "stay safe", "be polite", "plan ahead", "bring your passport",
    "chú ý an toàn", "chuẩn bị tốt", "ระวังความปลอดภัย", "เตรียมตัวให้พร้อม",
)

#: 非广西地名黑名单：本项目只覆盖广西 14 城，出现这些地名一定是模型幻觉。
#: 实测发生过：问「西街门票多少钱」答出「到达大理后…」（西街无票务事实，模型硬凑）。
FOREIGN_PLACES: tuple[str, ...] = (
    "大理", "丽江", "昆明", "西双版纳", "香格里拉市", "三亚", "厦门", "杭州", "苏州",
    "成都", "重庆", "西安", "北京", "上海", "广州", "深圳", "张家界", "黄山", "泰山",
    "Dali", "Lijiang", "Kunming", "Sanya", "Xiamen", "Hangzhou", "Beijing",
    "Shanghai", "Chengdu", "Xi'an", "Zhangjiajie",
)


def find_foreign_place(text: str) -> str:
    """返回文本里出现的第一个非广西地名（没有返回空串）。

    用途：作为**确定性护栏**兜住模型幻觉。提示词已经写了"不要提工具没给过的地名"，
    但实测模型仍会犯——所以再加一道代码检查，命中就改写回答而不是放给用户。
    """
    src = text or ""
    for place in FOREIGN_PLACES:
        if place in src:
            return place
    return ""


def scrub_foreign_places(text: str, *, locale: str = "zh-CN") -> tuple[str, str]:
    """把回答里的非广西地名幻觉清掉，返回 (清洗后文本, 命中的地名)。

    策略：**整句丢弃**含幻觉地名的句子（改写容易破坏语义），只保留其余句子；
    若全部句子都含幻觉，返回一句诚实的"查不到"，而不是半截乱码。
    """
    src = (text or "").strip()
    if not src:
        return src, ""
    hit = find_foreign_place(src)
    if not hit:
        return src, ""
    sentences = [s for s in re.split(r"(?<=[。！？\n])", src) if s.strip()]
    kept = [s for s in sentences if not find_foreign_place(s)]
    if not kept:
        fallback = {
            "zh-CN": "这个暂时没有可靠信息，建议到达后向景区或当地咨询处确认。",
            "en": "I don't have reliable information on that — best to confirm on site.",
            "vi-VN": "Mình chưa có thông tin đáng tin cậy, bạn nên xác nhận tại chỗ.",
            "th-TH": "ยังไม่มีข้อมูลที่น่าเชื่อถือ แนะนำให้สอบถามที่หน้างาน",
        }.get(locale, "这个暂时没有可靠信息。")
        return fallback, hit
    return "".join(kept).strip(), hit

#: 可执行事项的信号：含具体数字/时间/地名/动作之一。
_ACTIONABLE_RE = re.compile(
    r"(\d{1,2}[:：]\d{2}"          # 时刻 08:00
    r"|\d+\s*(元|块|km|公里|分钟|小时|岁|米)"  # 带单位的量
    r"|¥\s*\d+"
    r"|预约|预订|改走|换成|避开|建议(去|走|住|在)|不要|需要带|带上|准备"
    r"|门票|票价|开放时间|营业时间|限乘|禁忌"
    r"|book|reserve|avoid|instead|open at|closed|ticket)",
    re.IGNORECASE,
)

#: 事项分隔信号（编号列表 / 破折号 / 分号）。
_ITEM_SPLIT_RE = re.compile(r"(?:^|\n)\s*(?:\d+[.、)]|[-*•])\s*")

#: 高频虚词 2 字组合——命中它们不代表"用上了偏好"（如「有老」「同行」「能力」）。
#: 这些是记忆文本里常见的连接成分，滑窗会切出来，必须排除，否则 has_memory 恒真。
_STOP_GRAMS: frozenset[str] = frozenset({
    "有老", "同行", "能力", "行动", "受限", "偏好", "约束", "否决", "目标",
    "推断", "的人", "的人", "的是", "可以", "需要", "建议", "一个", "以及",
})


@dataclass
class PrepCheck:
    """准备建议的检查结果。"""

    item_count: int = 0
    has_memory: bool = False
    has_fact: bool = False
    empty_phrases: list[str] = field(default_factory=list)
    actionable: bool = False
    passed: bool = False
    reasons: list[str] = field(default_factory=list)

    def as_trace(self) -> dict:
        return {
            "kind": "prep_check",
            "item_count": self.item_count,
            "has_memory": self.has_memory,
            "has_fact": self.has_fact,
            "empty_phrases": self.empty_phrases,
            "actionable": self.actionable,
            "passed": self.passed,
            "reasons": self.reasons,
        }


def count_items(answer: str) -> int:
    """数「可执行事项」条数：优先按编号/项目符号数，否则按句数。

    无列表结构时按句切分并**全部计入**——"西街夜间打车难"这种没有数字的句子
    也是一条可执行事项（结论：别在西街打车）。原先用 `_ACTIONABLE_RE` 过滤，
    会把这类漏掉，导致明明是 3 条却数成 2 条。
    """
    text = (answer or "").strip()
    if not text:
        return 0
    blocks = [b for b in _ITEM_SPLIT_RE.split(text) if b.strip()]
    if len(blocks) > 1:
        return len(blocks)
    sentences = [s.strip() for s in re.split(r"[。\n；;]", text) if s.strip()]
    return len(sentences)


def check_preparation(
    answer: str,
    *,
    memories: str = "",
    citations: list[str] | None = None,
    min_items: int = 3,
    anonymous: bool = False,
) -> PrepCheck:
    """检查一条「准备建议」回答是否满足硬验收。

    Args:
        answer: 模型最终回答文本。
        memories: 注入的历史偏好文本（非空 = 有记忆可用）。
        citations: 工具返回的出处列表（非空 = 有事实依据）。
        min_items: 最少可执行事项数（默认 3）。
        anonymous: 匿名会话。**匿名用户没有长期记忆**（`user_id is None`），
            此时"未用上记忆"不算缺陷——只检查其余三项，避免把设计约束当 bug。
    """
    text = (answer or "").strip()
    check = PrepCheck()
    if not text:
        check.reasons.append("回答为空")
        return check

    check.item_count = count_items(text)
    check.actionable = bool(_ACTIONABLE_RE.search(text))
    # 记忆是否被"用上"：回答里出现记忆中的**实质关键词**才算。
    #
    # 两个坑（实测）：
    # 1. 必须剥掉 `[约束]/[偏好]/（推断）` 这类标签——它们不是内容；
    # 2. 不能按标点整段匹配（「同行有老人」在回答里写成「你带老人」就匹配不上），
    #    要用**2 字滑窗**做子串命中：记忆里出现「老人」，回答里有「老人」即算用上。
    if memories.strip():
        stripped = re.sub(r"\[[^\]]*\]|（[^）]*）|\([^)]*\)", " ", memories)
        # 中文按 2 字滑窗，英文/数字按词
        grams: set[str] = set()
        for chunk in re.split(r"[\s，,、；;：:。.！!？?/]+", stripped):
            if not chunk:
                continue
            if re.fullmatch(r"[A-Za-z0-9]+", chunk):
                grams.add(chunk.lower())
                continue
            for i in range(len(chunk) - 1):
                grams.add(chunk[i:i + 2])
        # 去掉高频虚词 2 字组合（"有老""同行"这类命中不代表用上了偏好）
        grams -= _STOP_GRAMS
        low_text = text.lower()
        check.has_memory = any(g in low_text for g in grams)
    check.has_fact = bool(citations) or bool(re.search(
        r"(出处|来源|台账|官网|据.{0,6}(数据|信息))", text))

    low = text.lower()
    check.empty_phrases = [p for p in EMPTY_PHRASES if p.lower() in low]

    if check.item_count < min_items:
        check.reasons.append(f"可执行事项 {check.item_count} 条 < {min_items}")
    if not check.has_memory and not anonymous:
        check.reasons.append("未用上任何历史偏好")
    if not check.has_fact:
        check.reasons.append("无出处/事实依据")
    if check.empty_phrases:
        check.reasons.append(f"含通用空话：{check.empty_phrases}")

    check.passed = not check.reasons
    return check
