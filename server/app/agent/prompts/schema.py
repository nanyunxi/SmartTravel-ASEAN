"""智能体结构化输出契约（设计文档 §5.5 / §5.7）。

编排器对 DeepSeek 只允许两种输出：
1. **抽取**：`{intent, slots, missing[], detected_locale, ask}`
2. **解释**：`{template_key, slots{}, citation_ids[]}`——只选模板与填槽，不允许自由文本。

Pydantic 校验失败即重试（§5.7）；连续失败走规则抽取兜底。
"""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from app.schemas.slots import SlotsIn

Intent = Literal["generate", "replan", "ask", "chat"]


class AskOption(BaseModel):
    label_key: str
    value: Any


class AskOut(BaseModel):
    slot: str
    question_key: str
    options: list[AskOption] = Field(default_factory=list)


class ExtractOut(BaseModel):
    """抽取阶段结构化输出。

    **增量语义**：`slots` 只承载「本轮用户明确说出的字段」，其余字段留缺省；
    真正的会话槽位由服务端用 `slot_policy.merge_extraction` 合并，不做整体覆盖。
    `provided` 声明本轮到底给了哪些字段（服务端据此判断哪些值可信、可以写回）；
    `missing` 由服务端重算，模型自报值仅作诊断，不参与决策。
    """

    intent: Intent = "generate"
    slots: SlotsIn
    #: 本轮用户明确提供的槽位名（days/origin/party/budget_cny/start_date…）
    provided: list[str] = Field(default_factory=list)
    #: 各槽位的抽取置信度（0-1）；低于阈值的字段服务端会转追问，不静默采用
    confidence: dict[str, float] = Field(default_factory=dict)
    missing: list[str] = Field(default_factory=list)
    detected_locale: str = "vi-VN"
    ask: AskOut | None = None


class ExplainOut(BaseModel):
    """解释阶段结构化输出：只选模板 + 填槽，数字由服务端注入。"""

    template_key: str
    slots: dict[str, Any] = Field(default_factory=dict)
    citation_ids: list[int] = Field(default_factory=list)


class ConflictOptionOut(BaseModel):
    key: Literal["less", "more"]
    title_key: str
    desc_key: str
    stats: dict[str, Any] = Field(default_factory=dict)
    plan: dict[str, Any] = Field(default_factory=dict)
    itinerary_id: int | None = None


EXTRACT_PROMPT = (
    "你是行程需求抽取器。从用户**本轮这条消息**中抽取结构化槽位，只输出一个 JSON 对象。\n"
    "输出必须是如下结构（注意 slots 是外层包装，所有槽位字段都在 slots 里面）：\n"
    '{"intent": "generate|replan|ask|chat", "slots": {...}, "provided": [...], '
    '"confidence": {...}, "detected_locale": "zh-CN|en|vi-VN|th-TH", "ask": null}\n'
    "slots 内的字段：days(int), origin(对象或null), party{adults,elders,children}, "
    "budget_cny(number或null), diet(string数组), interests(string数组), "
    "rhythm(relaxed|intensive), must_visit(int数组), locale, start_date, start_time, opt_in(string数组)。\n"
    "规则：\n"
    # 增量抽取：本次改造的核心。模型只报「这一句里出现的」字段，
    # 服务端会把它合并进会话已有槽位；模型若把没说的字段也填上，会覆盖用户早先给的信息。
    "- **只填本轮用户明确说出的字段**。用户这句话没提到的字段一律留缺省值，"
    "绝对不要从上下文、常识或历史猜测补全。\n"
    "- `provided` 必须列出本轮真正从这句话里读到的字段名（如 [\"days\",\"party\"]）；"
    "没读到任何字段时为 []。\n"
    "- `confidence` 给出每个 provided 字段的把握程度（0~1）。"
    "听清并确认的写 0.9 以上；靠推测、含糊、可能有歧义的写 0.5 以下。\n"
    "- 识别不到的字段保持缺省，不要编造。\n"
    "- origin 必须用户明确给出，禁止默认值；未给出时为 null。\n"
    "- rhythm 只能是 relaxed 或 intensive 两个值之一。\n"
    "- missing 由服务端重算，这里填 [] 即可。\n"
    # FIX-23：关键一条。实测 GLM 倾向用 null 表示"未识别"，但 days/rhythm/party/diet 等
    # 字段在 SlotsIn 里不接受 null（只有 origin/budget_cny/start_date 允许）。
    # 不写死这条，模型会输出 "days": null 导致校验失败并触发重试。
    "- **禁止输出 null 的字段**：days、rhythm、party、diet、interests、must_visit、opt_in、"
    "locale、start_time。未识别时用缺省值（days=1, rhythm=relaxed, "
    "party={adults:1,elders:0,children:0}, 数组用 []），并且**不要**把该字段写进 provided。\n"
    # FIX-23：实测模型会凭空编造日期（同一句话术多次运行得到 2023-01-01 / 2026-12-10
    # 等不同结果）。start_date 必须只能来自用户明示，否则为 null——服务端会用
    # 今天兜底（services/itinerary.py 的 `slots.start_date or _today_iso()`）。
    "- **start_date 禁止编造**：只有用户明确说了出发日期才填（格式 YYYY-MM-DD）；"
    "没说就填 null，绝不允许按“今天”或任意日期推测。\n"
    "- start_time 同理：用户没说具体出发时间就填 \"09:00\"（系统缺省），不要推测。\n"
    "- 只输出 JSON，不要解释，不要 markdown 代码块。\n"
    # FIX-23：实测「只描述结构」仍会失败，给出完整示例 JSON 后才稳定通过。
    # 示例里 start_date 故意用 null：若示例写成具体日期，模型会照抄那个日期。
    "示例输入：从桂林出发去阳朔玩两天，2个大人，预算2000元\n"
    "示例输出："
    '{"intent": "generate", "slots": {"days": 2, '
    '"origin": {"name": "桂林", "name_zh": "桂林", "lat": 25.27, "lng": 110.29}, '
    '"party": {"adults": 2, "elders": 0, "children": 0}, "budget_cny": 2000, '
    '"diet": [], "interests": [], "rhythm": "relaxed", "must_visit": [], '
    '"locale": "zh-CN", "start_date": null, "start_time": "09:00", "opt_in": []}, '
    '"provided": ["days", "origin", "party", "budget_cny"], '
    '"confidence": {"days": 0.95, "origin": 0.9, "party": 0.95, "budget_cny": 0.95}, '
    '"missing": [], "detected_locale": "zh-CN", "ask": null}\n'
    # 增量示例：只改预算的第二轮，其余字段一律留缺省且不进 provided——
    # 服务端会保留上一轮的天数/出发地/同行人。
    "示例输入：预算改成 500\n"
    "示例输出："
    '{"intent": "generate", "slots": {"days": 1, '
    '"origin": null, "party": {"adults": 1, "elders": 0, "children": 0}, "budget_cny": 500, '
    '"diet": [], "interests": [], "rhythm": "relaxed", "must_visit": [], '
    '"locale": "zh-CN", "start_date": null, "start_time": "09:00", "opt_in": []}, '
    '"provided": ["budget_cny"], "confidence": {"budget_cny": 0.95}, '
    '"missing": [], "detected_locale": "zh-CN", "ask": null}'
)

EXPLAIN_PROMPT = (
    "你是行程解释器。给定可用模板键与槽位，只选择 template_key 并填槽，输出 JSON。\n"
    "禁止自由文本，禁止生成任何数字；数字由服务端注入。\n"
    "只输出 JSON。"
)

# 完整系统提示词按阶段从 .txt 文件加载（落地设计 §12），与上方的结构化指令分离。
from app.agent.prompts import loader  # noqa: E402

SYSTEM_PROMPT_EXTRACT = loader.EXTRACT_PROMPT()
SYSTEM_PROMPT_EXPLAIN = loader.EXPLAIN_PROMPT()
SYSTEM_PROMPT_CONFLICT = loader.CONFLICT_PROMPT()
SYSTEM_PROMPT_CHAT = loader.CHAT_PROMPT()
