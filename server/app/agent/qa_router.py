"""问答轨一跳工具路由（改造任务 1）。

双轨制：规划轨（槽位抽取 → 求解 → 校验）完全不动；本模块只服务问答轨——
"理解问题 → 选工具 → 执行 → 带出处回答 → 拉回规划"。

设计纪律（提示词 §一 / §二 任务 1）：
- 规则快路径优先：规划 / 推荐 / identity / greeting / off_topic 五类走原分支，**不调 LLM**；
  只有 plan_chitchat / 抽取后无槽位命中的模糊文本才走 LLM 一跳。
- LLM 协议：temperature=0、3s 超时、只输出 JSON；低置信 / 非法工具一律 none。
- 路由结果缓存：route:v1:{locale}:{问题归一化}，TTL 3600s，同一表达不重复花钱。
- 纯只读：不写槽位、不计轮次、不发 warning。

借 ReAct 的"决定调哪个工具"，不借完整多轮循环：一跳足够，2–4 次往返超时风险高。
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any

from app.agent.intent_router import IntentRouter
from app.core import kv

logger = logging.getLogger("zhiyou.agent.qa_router")

#: LLM 允许输出的工具枚举（禁止编造工具名）。
TOOL_NAMES: frozenset[str] = frozenset({
    "fact_hours", "fact_ticket", "fact_taboo", "fact_transfer",
    "weather", "recommend_pois", "poi_search", "web_search", "none",
})

#: 规则快路径：这些意图直接交回 FSM 原分支，不进 LLM 一跳。
_FAST_INTENTS: frozenset[str] = frozenset({
    "itinerary_plan", "itinerary_adjust", "confirmation",
})

#: 规则一跳：无需 LLM 就能确定的高频问法（也走缓存）。
# 严格限定句式，避免"西街好玩吗"这类主观问被误判成 hours。
_RULE_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(几点|什么时候|何时).{0,8}(开门|关门|营业|开放|闭园|营业时间|开放时间)|"
                r"(开门|关门|营业|开放|闭园).{0,6}(时间|吗|没)|(营业|开放)时间|"
                r"(晚上|白天|下午|上午).{0,6}(还能|可以|能).{0,4}(进|去|逛)|"
                r"它.{0,4}(几点|什么时候).{0,6}(开|关)"), "fact_hours"),
    (re.compile(r"(要票|要门票|收门票|门票.{0,4}(多少|钱|吗)|票价|多少钱|收费吗|免费的?吗)"), "fact_ticket"),
    (re.compile(r"(天气|气温|下雨|下雨吗|热不热|冷不冷|温度|雨季|降雨|降水|气候|不下雨)"), "weather"),
    (re.compile(r"(怎么去|怎么走|交通|多远|有多远|班车|末班|首班|地铁|公交|打车)"), "fact_transfer"),
    (re.compile(r"(禁忌|注意什么|注意事项|不能带|适合老人|适合小孩|适合亲子)"), "fact_taboo"),
    (re.compile(r"(在哪里|在哪|地址|附近有什么|附近.{0,4}(吃|玩|住))"), "poi_search"),
    # 本地台账没有、需要外部信息时，走联网搜索（只作补充参考，不编造）。
    (re.compile(r"(最新|最近.{0,4}(政策|规定|票价|开放|交通)|有没有.{0,6}(新|变|改)|现在.{0,4}(能不能|是否))"), "web_search"),
)

#: 除推荐以外的其他工具信号（事实/天气/交通/禁忌/POI/联网）。
#: 用于把「推荐 + 其他」的复合问法送进多步图，让规划器同时处理多件事，
#: 而不是被推荐快路径整体抢走（实测：「阳朔天气怎么样，顺便推荐几个景点」
#: 若走推荐流，天气部分会被丢弃）。
_OTHER_TOOL_SIGNAL_RE = re.compile(
    r"(几点|什么时候|营业|开放|关门|开门|票价|门票|多少钱|收费|要票|"
    r"天气|气温|下雨|温度|怎么去|怎么走|交通|多远|班车|末班|首班|"
    r"禁忌|注意什么|适合老人|适合小孩|"
    r"在哪里|在哪|地址|附近有什么|"
    r"最新|最近|现在|能不能|是否|有没有.{0,6}(新|变|改))"
)


def has_other_tool_signal(text: str) -> bool:
    """文本里是否还带有**除推荐之外**的工具信号（用于识别复合问法）。"""
    return bool(_OTHER_TOOL_SIGNAL_RE.search(text or ""))

#: 已知城市名（用于 weather 工具补 city 参数，不编造其他城市）。
_CITY_NAMES: tuple[str, ...] = (
    "桂林", "阳朔", "南宁", "柳州", "北海", "崇左", "贺州", "河池", "来宾", "钦州", "防城港", "贵港", "玉林", "百色",
    "west街", "西街",
)


@dataclass
class RouteDecision:
    tool: str
    args: dict[str, str] = field(default_factory=dict)
    confidence: float = 0.0
    source: str = "llm"            # rule / llm / cache / fast / none
    cache_hit: bool = False
    latency_ms: int = 0

    def as_cache_value(self) -> dict[str, Any]:
        return {"tool": self.tool, "args": self.args, "confidence": self.confidence}


def normalize_question(text: str) -> str:
    """问题归一化：只留字母数字和汉字，供路由与答案缓存共用。"""
    return re.sub(r"[^0-9a-zA-Z\u4e00-\u9fff]+", "", (text or "").lower())


def _rule_route(text: str) -> str | None:
    """规则一跳：只认明确句式，拿不准交 LLM。"""
    for pattern, tool in _RULE_PATTERNS:
        if pattern.search(text):
            return tool
    return None


def _context(snapshot: Any) -> dict[str, str]:
    """从快照只读提取上下文（目的地/城市/日期），不修改任何状态。"""
    if snapshot is None:
        return {}
    out: dict[str, str] = {}
    dest = getattr(snapshot, "destination", None)
    if isinstance(dest, list) and dest:
        out["destination"] = str(dest[0])
    elif isinstance(dest, str) and dest:
        out["destination"] = dest
    slots = getattr(snapshot, "slots", None)
    if isinstance(slots, dict):
        d = slots.get("destination")
        if isinstance(d, list) and d:
            out["destination"] = str(d[0])
        elif isinstance(d, str) and d:
            out["destination"] = d
        city = slots.get("city")
        if isinstance(city, str) and city:
            out["city"] = city
        date = slots.get("date") or slots.get("start_date")
        if isinstance(date, str) and date:
            out["date"] = date
    if "city" not in out and out.get("destination"):
        out["city"] = out["destination"]
    return out


def _build_args(tool: str, text: str, context: dict[str, str]) -> dict[str, str]:
    """只从原话和上下文提取参数，不编造 POI 名 / 城市 / 日期。"""
    args: dict[str, str] = {}
    if tool in ("fact_hours", "fact_ticket", "fact_taboo", "fact_transfer", "poi_search"):
        # POI：原话里直接出现的已知地名优先，其次用上下文目的地下句法补全。
        poi = next((name for name in _CITY_NAMES if name in text and name != "west街"), "")
        if not poi:
            poi = context.get("destination", "") or context.get("city", "")
        if poi:
            args["poi"] = poi
        # 保留原话：工具层要用它分词定位具体景点（「独秀峰」不在城市表里，
        # 只靠 poi 参数会退化成城市名，进而把别的景点答给用户）。
        # poi_search 走的是 POI 名称检索，不传整句以免把「在哪/几点」这类疑问词当检索词。
        if tool in ("fact_hours", "fact_ticket", "fact_taboo", "fact_transfer"):
            args["keyword"] = text
    if tool in ("weather", "recommend_pois"):
        city = next((name for name in _CITY_NAMES if name in text and name not in ("west街", "西街")), "")
        if not city:
            city = context.get("city", "") or context.get("destination", "")
        if city:
            args["city"] = city
    if tool == "weather":
        # 日期只从原话明确解析，解析不出留空由工具层用当天。
        if re.search(r"明天|明日|tomorrow|ngày mai|พรุ่งนี้", text):
            args["date"] = "tomorrow"
        elif re.search(r"后天|ngày mốt|มะรืนนี้", text):
            args["date"] = "day_after_tomorrow"
        elif re.search(r"今天|今日|today|hôm nay|วันนี้", text):
            args["date"] = "today"
    if tool == "recommend_pois":
        theme = "sights"
        if re.search(r"住宿|酒店|民宿|住哪", text):
            theme = "lodging"
        elif re.search(r"美食|小吃|吃什么|好吃的", text):
            theme = "food"
        elif re.search(r"文化|历史|人文|古镇|博物馆", text):
            theme = "culture"
        args["theme"] = theme
    if tool == "web_search":
        # 搜索词用整句（去掉疑问词冗余），只从原话取，不编造。
        query = re.sub(r"[?？!！。，,、~～…\s]+", "", text)
        if query:
            args["query"] = query[:120]
    return args


_ROUTE_SYSTEM = """你是旅行助手的问题理解器。判断用户在问什么、该用哪个工具，只输出 JSON，不要聊天。
可用工具：
- fact_hours(开放时间/营业时间/几点开门关门)
- fact_ticket(票价/门票/要钱吗)
- fact_taboo(禁忌/注意事项/适合老人小孩吗)
- fact_transfer(交通/怎么去/多远)
- weather(天气/气温/下雨/冷热，通常需要城市与日期)
- recommend_pois(推荐/必去/值得去/好玩的景点)
- poi_search(具体 POI 位置/在哪/附近有什么)
- web_search(本地台账没有的实时/最新信息，联网检索，只作补充参考)
- none(以上都不是，或是闲聊/跑题)
规则：
1. 只选一个工具；参数只填原话或上下文里明确出现的值，不得编造；
2. 「那附近」「它几点开」中的指代，用上下文里的已确认目的地解析；
3. 用户同时在规划行程（天数/住宿/路线）→ tool 必须是 none，交给规划流程；
4. 拿不准就 {"tool":"none","confidence":0}；绝不编造工具名、景点名、日期；
5. 输出格式：{"tool":"...","args":{"poi":"","city":"","date":""},"confidence":0.0~1.0}"""


def _normalize_decision(raw: Any, text: str, context: dict[str, str]) -> RouteDecision:
    """把任意 LLM 输出收窄成安全决策（白名单 + 置信度）。"""
    if not isinstance(raw, dict):
        return RouteDecision("none", {}, 0.0, source="llm")
    tool = str(raw.get("tool") or "none")
    if tool not in TOOL_NAMES:
        tool = "none"
    try:
        confidence = float(raw.get("confidence", 0.0))
    except (TypeError, ValueError):
        confidence = 0.0
    if confidence < 0.5 or tool == "none":
        return RouteDecision("none", {}, 0.0, source="llm")
    args = raw.get("args") if isinstance(raw.get("args"), dict) else {}
    safe: dict[str, str] = {}
    for key in ("poi", "city", "date", "theme"):
        value = args.get(key)
        if isinstance(value, str) and value.strip():
            safe[key] = value.strip()[:80]
    if not safe:
        safe = _build_args(tool, text, context)
    return RouteDecision(tool, safe, confidence, source="llm")


def _cache_key(locale: str, text: str) -> str:
    return f"route:v1:{locale}:{normalize_question(text)}"


async def route_question(
    text: str,
    *,
    locale: str,
    snapshot: Any = None,
    pending_ask: str | None = None,
    llm_complete=None,
) -> RouteDecision:
    """问答轨一跳路由主入口。

    Args:
        text: 用户原话。
        locale: 当前语言（缓存键的一部分）。
        snapshot: 会话快照（含已确认目的地，用于指代消解；只读）。
        pending_ask: 当前追问项（仅进 prompt，不改状态）。
        llm_complete: 可注入的 LLM 出口，签名同 `app.llm.agent.complete`；
            缺省使用真实出口（惰性导入避免循环依赖）。

    Returns:
        RouteDecision：tool / args / confidence / source / cache_hit / latency_ms。
        调用方依据 tool == 'none' 走静态兜底。
    """
    started = time.monotonic()
    text = (text or "").strip()
    context = _context(snapshot)

    # ① 规则快路径：规划 / 推荐 / identity / greeting / off_topic 不动，不调 LLM。
    try:
        intent = IntentRouter().resolve(text, snapshot)
    except Exception:
        intent = None
    if intent is not None:
        if intent.intent in _FAST_INTENTS or (
            intent.intent == "general_chat"
            and intent.payload.get("kind") in ("identity", "greeting", "off_topic")
        ):
            return RouteDecision("none", {}, 0.0, source="fast",
                                 latency_ms=int((time.monotonic() - started) * 1000))
        if intent.intent == "recommend":
            return RouteDecision("recommend_pois", _build_args("recommend_pois", text, context),
                                 0.85, source="fast",
                                 latency_ms=int((time.monotonic() - started) * 1000))
        if intent.intent == "fact_query":
            # fact_query 走规则一跳（不调 LLM），但仍写缓存以统一 trace 的 cache_hit 标记。
            cached = kv.get(_cache_key(locale, text))
            if isinstance(cached, dict):
                d = _normalize_decision(cached, text, context)
                d.source = "cache"
                d.cache_hit = True
                d.latency_ms = int((time.monotonic() - started) * 1000)
                return d
            tool = _rule_route(text) or "fact_hours"
            decision = RouteDecision(tool, _build_args(tool, text, context),
                                     0.85, source="fast",
                                     latency_ms=int((time.monotonic() - started) * 1000))
            kv.set_ex(_cache_key(locale, text), decision.as_cache_value(), 3600)
            return decision

    # ② 缓存命中：同一问法第二次不再调 LLM。
    cached = kv.get(_cache_key(locale, text))
    if isinstance(cached, dict):
        d = _normalize_decision(cached, text, context)
        d.source = "cache"
        d.cache_hit = True
        d.latency_ms = int((time.monotonic() - started) * 1000)
        return d

    # ③ 规则一跳（高频口语，确定性且零成本）。
    rule_tool = _rule_route(text)
    if rule_tool is not None:
        decision = RouteDecision(rule_tool, _build_args(rule_tool, text, context),
                                 0.9, source="rule",
                                 latency_ms=int((time.monotonic() - started) * 1000))
        kv.set_ex(_cache_key(locale, text), decision.as_cache_value(), 3600)
        return decision

    # ④ LLM 一跳：temperature=0、3s 超时、JSON 输出。
    complete = llm_complete
    if complete is None:
        from app.llm.agent import complete as _complete

        complete = _complete
    prompt = (
        f"{_ROUTE_SYSTEM}\n\n"
        f"用户原话：{text}\n当前语言：{locale}\n"
        f"上下文：正在问 {pending_ask or '无'}；"
        f"已确认 {{目的地: {context.get('destination', '')}, "
        f"城市: {context.get('city', '')}, 日期: {context.get('date', '')}}}（可能为空）"
    )
    try:
        raw_text, _usage = await asyncio.wait_for(
            complete(
                [{"role": "user", "content": prompt}],
                json_mode=True, temperature=0, max_tokens=160,
            ),
            timeout=3.0,
        )
        raw = json.loads(raw_text)
    except Exception:
        raw = None
    decision = _normalize_decision(raw, text, context)
    # 缓存决策（含 none，避免闲聊反复调 LLM）。
    kv.set_ex(_cache_key(locale, text), decision.as_cache_value(), 3600)
    decision.latency_ms = int((time.monotonic() - started) * 1000)
    return decision
