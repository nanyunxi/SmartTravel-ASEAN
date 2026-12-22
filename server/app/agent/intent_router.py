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

INTENTS = ("itinerary_plan", "itinerary_adjust", "fact_query", "general_chat", "confirmation", "recommend")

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
    # 口语化票务问法（「兴坪要票不」「西街收钱吗」原先匹配不到，掉进排程链路）。
    r"要票", r"要门票", r"收门票", r"收钱", r"收费", r"免票", r"免费吗",
    # 天气/气候类（「什么时候结束雨季」「什么时候不下雨」）：走问答轨查天气/联网，
    # 不能被当成规划请求反复追问出发地（实测缺陷）。
    r"下雨", r"雨季", r"降雨", r"降水", r"气候", r"不下雨", r"什么时候.{0,6}(雨季|下雨|降雨|降水)",
]

# 规划类信号（主对象是具体目的地行程）
# 扩充：线路 / 路线 / 行程单 —— 首页「线路」入口的预置话术是「帮我设计一条广西线路」，
# 此前不含任何 PLAN_SIGNALS，会被判成 general_chat（闲聊）而不是排程。
PLAN_SIGNALS = [
    r"行程", r"安排", r"规划", r"怎么玩", r"怎么玩", r"两天", r"三天", r"一天",
    r"两天一晚", r"行程单", r"计划.{0,4}天",
    r"线路", r"路线", r"设计.{0,6}(线路|路线|行程)", r"排行程", r"排个行程",
]

# 推荐类信号（只要推荐清单，不要排程）：首页「景点 / 文化 / 住宿 / 美食」四个入口。
# 判定优先级高于 FACT_SIGNALS（后者要求「有事实信号且无规划信号」），
# 且明确**不含**规划信号：命中这里就不进 EXTRACT→SOLVE 链路。
RECOMMEND_SIGNALS = [
    r"推荐", r"介绍.{0,6}(景点|好玩|去处)",
    # 「有哪些/有什么 + 对象」是同一类问法的两种口语变体。
    # 2026-12-22 补「有什么」：实测「桂林有什么景点」原先无信号 → 落 general_chat，
    # 而这是最常见的问法之一，不该只在「有哪些」上生效。
    r"有(?:哪些|什么|啥).{0,6}(景点|好玩|去处|美食|住宿|城市|地方|主题)",
    r"必去", r"值得去", r"值得玩", r"好玩吗", r"有什么.{0,4}好玩的",
    # 聚合维度（2026-12-22 数据驱动重构）：城市 / 主题 / 等级
    r"哪些.{0,4}城市", r"哪个.{0,4}城市", r"去.{0,2}什么城市", r"什么城市",
    r"哪些.{0,4}主题", r"什么.{0,4}主题", r"哪种.{0,4}(类型|主题)",
    r"[0-9]A.{0,6}(景区|景点)", r"哪些.{0,4}[0-9]A",
]

#: 广西地级市（用于从自由文本里抽城市限定词）。
#:
#: 为什么硬编码：这是**行政区划**，不是业务数据，变化极慢（最近一次是 2002 年）。
#: 从 pois.city 动态读也行，但意图识别发生在 DB 查询之前，
#: 且这里需要的是"用户可能提到的城市名"，比"库里有 POI 的城市"更宽。
#: 加新城市只改这一行。
CITY_NAMES: tuple[str, ...] = (
    "南宁", "柳州", "桂林", "梧州", "北海", "防城港", "钦州",
    "贵港", "玉林", "百色", "贺州", "河池", "来宾", "崇左",
    "阳朔", "龙胜", "三江", "兴安", "荔浦", "恭城", "资源",
)


def extract_city(text: str) -> str | None:
    """从自由文本里抽城市限定词（「桂林有什么景点」→「桂林市」）。

    为什么需要：`_run_recommend` 原先只从结构化 `action` 取 city，
    自由文本里的「桂林」被完全忽略——实测「桂林有什么景点」会推荐南宁的景点。

    返回带「市」后缀的规范名（与 `pois.city` 一致）；抽不到返回 None（不猜）。
    县级地名（阳朔/龙胜等）直接返回原名，由调用方按 `Poi.city` 或 `district` 匹配。
    """
    src = text or ""
    for name in CITY_NAMES:
        if name in src:
            # 已带「市」的不重复加
            if src.find(name + "市") >= 0:
                return name + "市"
            # 地级市补「市」；县级（阳朔等）保持原名
            if name in ("阳朔", "龙胜", "三江", "兴安", "荔浦", "恭城", "资源"):
                return name
            return name + "市"
    return None

# 话题边界（语义归一层 规范 B）：三类跑题，三种口径，fsm 据此短路返回。
# 纯正则细分，不新增依赖、不改事件契约。
IDENTITY_SIGNALS = [
    r"你是什么模型", r"什么模型", r"你是谁", r"谁开发", r"谁做的你", r"你叫什么",
    r"用什么\s*(模型|ai|引擎|大模型)", r"是不是人", r"是真的人吗",
    r"chatgpt|deepseek|gpt-?\d|claude|gemini|通义|文心|kimi|智谱", r"你的(底|底层)模型",
]
OFF_TOPIC_SIGNALS = [
    r"写代码|编程|写程序|debug|修电脑",
    r"(python|java|javascript|c\+\+|golang|rust|代码|算法|快排|排序|函数|脚本|sql|正则)",
    r"讲(个|一)?(故事|笑话)|说个笑话|唱歌|画画",
    r"写(作业|论文|作文|报告|周报)|做(表格|ppt)",
    r"时事|政治|新闻联播|股票|基金|炒币|赌博|贷款",
]
# 规划相关闲聊：与规划有关、但当前回答不了（要走事实台账），答完拉回规划
PLAN_CHITCHAT_SIGNALS = [
    r"好玩吗|值得去吗|适合.{0,10}吗|冷不冷|热不热|天气怎么样|天气如何",
    r"带老人|带小孩|带娃|亲子适合|老人能去",
    r"(安全|危险)吗",
]
# 旅行常识闲聊（规范 B 扩展）：不依赖台账、也没有具体数字的旅行建议类问题。
# 典型实测：「需要带羽绒服吗」——既没有事实信号也没有规划信号，旧实现会掉进
# 槽位抽取，被当成「没听懂」反复追问目的地，用户体感就是「它只肯回答排程」。
# 这类问题走**对话轨**：由 LLM 结合上下文与实时天气组织建议，答完再拉回规划。
# 注意判定顺序在 PLAN_CHITCHAT 之后（「冷不冷」仍走天气台账），且带数值型
# 规划字段的句子（「2 个人要带什么」）不算闲聊，交给抽取。
TRAVEL_CHAT_SIGNALS = [
    r"(需要|要|要不要|得|用不用|用不必).{0,4}(带|准备|穿)",
    r"(带|穿|准备).{0,4}(羽绒服|外套|冲锋衣|雨衣|雨伞|防晒|帽子|墨镜|鞋|药品|药|证件|现金|充电|插头|驱蚊)",
    r"穿什么|穿啥|怎么穿|带什么|需要带什么",
    r"(几月|什么时候|什么季节|哪个季节).{0,8}(去|来|最好|合适|适合|好玩)",
    r"最佳(季节|时间|月份)|旺季|淡季",
    r"(适合|能不能|可以).{0,8}(老人|小孩|孩子|亲子|孕妇|婴儿)",
    r"(注意事项|注意什么|有什么要注意|要小心)",
    r"(语言|英语|中文|沟通).{0,6}(通|行|方便|吗)",
    r"(支付宝|微信支付|刷卡|现金|支付|付款)",
    r"(签证|免签|入境|护照|海关)",
    r"(第一次|初次).{0,6}(去|来)",
]
# 纯问候：「你好」「在吗」。**整句必须只是问候**（长度与锚点双卡）——
# 「你好，帮我规划桂林三天」是规划请求，不能被问候分支吃掉。
GREETING_SIGNALS = [
    r"(?i)^(你好|您好|哈喽|嗨|在吗|在不在|hi|hello)[!！。？?~．\s]*$",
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

        # 3. 推荐类（只要清单，不排程）：首页「景点 / 文化 / 住宿 / 美食」入口。
        #    必须在 FACT_SIGNALS / PLAN_SIGNALS 之前裁决——「推荐桂林必去景点」既没有
        #    事实信号也没有规划信号，原先会落到 general_chat（闲聊），点入口等于点「开始规划」。
        #    同时带规划信号时仍走排程：「推荐一条两天线路」是排程，不是清单。
        if self._any(RECOMMEND_SIGNALS, text) and not self._any(PLAN_SIGNALS, text):
            return IntentResult("recommend", 0.85, payload={
                "scope": self._recommend_scope(text),
                # 自由文本里的城市限定词（「桂林有什么景点」→ 桂林市）。
                # 抽不到就是 None，由 fsm 决定是否追问城市——不猜。
                "city": extract_city(text),
            })

        # 4. 事实查询（只需报事实点）
        if self._any(FACT_SIGNALS, text) and not self._any(PLAN_SIGNALS, text):
            return IntentResult("fact_query", 0.85)

        # 5. 规划类（主对象是具体目的地行程）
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
            return IntentResult("general_chat", 0.6,
                                payload={"kind": self._chat_kind(text)})
        return IntentResult("general_chat", 0.5, needs_clarify=True,
                            payload={"kind": self._chat_kind(text)})

    def _chat_kind(self, text: str) -> str:
        """general_chat 的细分（规范 B）：identity / plan_chitchat / travel_chat / off_topic / 空串。

        fsm 收到非空 kind 时**短路返回**：不走抽取、不走追问轮次计数、不动 slots——
        「你是什么模型」掉进槽位抽取会被当成「抽不出东西的文本」，触发
        「理解可能不准」警告并消耗该槽位的追问次数（规范 B 指出的实测缺陷）。
        """
        if self._any(IDENTITY_SIGNALS, text):
            return "identity"
        if self._any(OFF_TOPIC_SIGNALS, text):
            return "off_topic"
        if self._any(PLAN_CHITCHAT_SIGNALS, text):
            # 「预算三百，带老人」是规划输入（有明确数值/预算），不是事实闲聊；
            # 但「西街适合老人吗」只是问台账属性，没有数值型规划字段——仍走问答轨。
            # 用「数值型字段信号」而非 has_any_slot_signal（后者把「老人」当偏好，误伤）。
            if not self._has_numeric_slot_signal(text):
                return "plan_chitchat"
        if self._any(TRAVEL_CHAT_SIGNALS, text) and not self._has_numeric_slot_signal(text):
            return "travel_chat"
        if self._any(GREETING_SIGNALS, text):
            return "greeting"
        return ""

    # -- 规则辅助 --

    def _check_decline(self, text: str) -> bool:
        """全部片段为完整拒绝形才结算（对齐 dsa）。"""
        matched = any(re.search(p, text) for p in DECLINE_PATTERN)
        if not matched:
            return False
        # 拒绝词构成整句的主要成分（短句、无新需求词）
        new_demand = re.search(r"行程|安排|规划|怎么|几天|预算|线路|路线", text)
        return not new_demand or len(text) <= 12

    def _any(self, patterns: list[str], text: str) -> bool:
        return any(re.search(p, text) for p in patterns)

    @staticmethod
    def _has_numeric_slot_signal(text: str) -> bool:
        """是否带有**数值型/明确**规划字段（天数 / 人数 / 预算 / 日期）。

        用于把「预算三百，带老人」这类规划输入从句子的 plan_chitchat 判定里排除；
        不能用 slot_policy.has_any_slot_signal——它把「老人」当兴趣偏好，
        会误伤「西街适合老人吗」这类纯事实询问。
        """
        return bool(
            re.search(r"\d+\s*(天|日|人|个|块|元|百|千|万)|[一二两三四五六七八九十]+\s*(天|人|个|百|千)", text)
            or re.search(r"预算|花费|多少钱|块钱", text)
            or re.search(r"\d{4}-\d{1,2}-\d{1,2}|\d{1,2}月\d{1,2}[日号]", text)
        )

    def _signal_count(self, text: str) -> int:
        return sum(1 for group in (ADJUST_SIGNALS, FACT_SIGNALS, PLAN_SIGNALS, RECOMMEND_SIGNALS)
                   if self._any(group, text))

    @staticmethod
    def _recommend_scope(text: str) -> str:
        """从文本判断推荐范围（结构化 action 优先，这里是自由文本的兜底）。

        取值与 `services/recommend` 的 scope 一致：
        `sights` / `culture` / `lodging` / `food`，以及三个**聚合维度**
        `city` / `theme` / `level`（由 `recommend.AGG_DIMENSIONS` 注册）。

        判定顺序按「越具体越优先」：
        1. **level**（「推荐 5A 景区」）——最具体，有明确等级；
        2. **theme**（「推荐什么主题的景点」）；
        3. **city**（「推荐去什么城市」）；
        4. food / lodging / culture / sights。

        **为什么 city 优先于其它主题词**：实测「推荐去什么城市」若先匹配到
        sights 就会推荐景点、再反问城市——正是原先卡死的场景。
        判据是「推荐对象是城市」而非「提到了城市」：
        - 「推荐去什么城市」「哪个城市值得玩」→ city
        - 「桂林有什么景点」→ sights（城市是限定词，不是推荐对象）
        - 「推荐去哪个城市吃美食」→ food（主题词更具体）
        """
        # 1. 等级维度：出现 5A/4A 等明确等级
        m = re.search(r"([2-5])\s*A", text, re.IGNORECASE)
        if m:
            return "level"

        # 2. 主题维度：问"什么主题/类型"
        if re.search(r"什么.{0,4}主题|哪些.{0,4}主题|哪种.{0,4}(类型|主题)|"
                     r"主题.{0,4}(推荐|有哪些)", text, re.IGNORECASE):
            return "theme"

        # 3. 城市维度：推荐对象是城市
        if re.search(r"城市|哪些地方|去哪儿|去哪里|去哪玩|哪个地方|"
                     r"city|cities|thành phố|เมือง", text, re.IGNORECASE):
            # 有更具体的主题词时按主题走（「推荐去哪个城市吃美食」→ food）
            if not re.search(r"美食|小吃|吃什么|特色菜|food|ẩm thực|อาหาร", text, re.IGNORECASE):
                if not re.search(r"住宿|酒店|民宿|宾馆|hotel|khách sạn|ที่พัก", text, re.IGNORECASE):
                    return "city"

        if re.search(r"住宿|酒店|民宿|宾馆|住哪|住哪里|stay|hotel|khách sạn|ที่พัก", text, re.IGNORECASE):
            return "lodging"
        if re.search(r"美食|小吃|吃什么|吃什么好|特色菜|food|ẩm thực|อาหาร", text, re.IGNORECASE):
            return "food"
        if re.search(r"文化|历史|人文|古镇|非遗|博物馆|culture|history|văn hóa|วัฒนธรรม", text, re.IGNORECASE):
            return "culture"
        return "sights"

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
