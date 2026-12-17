"""槽位完整性与追问策略（唯一判据来源）。

设计目标（对齐设计文档 §5.4 默认值表 + 「信息不完整不许出报告」的要求）：

1. **增量抽取**：模型每轮只报「本轮用户明确给出的字段」（`provided`），
   服务端把它合并进会话已有槽位，不再整体覆盖——避免「第二轮把天数冲掉」。
2. **完整性由服务端判定**：`missing` 只由本模块计算，模型自报的 `missing` 一律丢弃。
3. **没有的信息必须问**：缺关键槽位就不进入求解，追问不设轮次上限；
   用户可显式选择「先用默认值」，此时该字段记入 `assumed` 并在界面标注。
4. **出发地无默认**：origin 不提供「用默认」选项，只能用户点选或明确说出。

字段分三档：
- `REQUIRED`：不确认绝不求解（origin / days / party）；
- `ASKABLE`：缺失时追问一次，允许用户显式跳过并标注默认（start_date / budget_cny）；
- 其余（diet / interests / rhythm / must_visit …）：缺失即按空/默认处理，不追问。
"""
from __future__ import annotations

import re
from typing import Any, Iterable

from app.schemas.slots import SlotsIn

#: 硬必填：任一缺失都不进入求解（origin 永不给默认）。缺什么问什么，不设轮次上限。
REQUIRED: tuple[str, ...] = ("origin", "days", "party")

#: 可回退项：缺失时不追问，按默认值填充并在界面标注「按默认假设生成」。
#: 依据设计文档 §5.4 默认值表——这些字段允许回退，但必须标注，不允许静默。
DEFAULTABLE: tuple[str, ...] = ("start_date", "start_time", "budget_cny", "rhythm")

#: 追问顺序：先问影响最大、最容易回答的（出发地 → 天数 → 同行人）
ASK_ORDER: tuple[str, ...] = REQUIRED

#: 「问一次、可跳过」的附加追问（在 REQUIRED 全部答完之后才追加）。
#: 这些项缺失**不阻塞求解**——用户点「先用默认」即按默认值继续，只是必须让他知道
#: 有这回事、并且有机会改。`start_time` 之所以在这里而不是 REQUIRED：
#: 早上几点出发是个真实决策点（影响当天能排几个点），但把它设成硬必填会让
#: 只想快速看方案的用户多卡一轮，代价大于收益。
#:
#: 顺序即追问顺序：先问时间（影响排程最大），再问多城/住宿/餐饮（纯偏好）。
#: 全部可跳过，且一轮只问一个，不会把用户淹掉。
ASKABLE_EXTRA: tuple[str, ...] = (
    "start_time", "destination", "lodging_area", "meal_pref",
)

#: 允许用户显式选择「先用默认值」的槽位（origin 不在其中：禁止默认）
ASSUMABLE: frozenset[str] = frozenset({
    "days", "party", "start_date", "budget_cny", "start_time",
    "destination", "lodging_area", "meal_pref",
})

#: 附加追问里「问一次可跳过」的项：用户回「是的 / 先用默认」即采用当前值。
#: 与 `ASSUMABLE` 的区别：这里只覆盖**不阻塞求解**的附加项，硬必填（origin/days/party）
#: 不接受「是的」这种含糊应答——那些必须拿到真实值。
ASSUMED_EXTRA: frozenset[str] = frozenset(ASKABLE_EXTRA) & ASSUMABLE

#: 显式跳过标记：choice.value 里带这个键即视为「用户同意用默认值」
ASSUME_FLAG = "__assume__"

#: 默认值表（仅 ASSUMABLE 内的字段；与设计文档 §5.4 对齐）
DEFAULTS: dict[str, Any] = {
    "days": 1,
    "party": {"adults": 1, "elders": 0, "children": 0},
    "start_date": None,   # None = 今天（由服务端按项目时区填充）
    "budget_cny": None,   # None = 不约束预算
    "start_time": "09:00",
    # 多城/住宿/餐饮的「跳过」语义 = 不限定（空列表 / None），
    # 由求解器与推荐层按「未指定」处理，不是给一个假的城市名。
    "destination": [],
    "lodging_area": None,
    "meal_pref": [],
}

#: 可被「本轮提供」标记的槽位名（含非必填项，便于前端展示）
SLOT_FIELDS: tuple[str, ...] = (
    "days", "origin", "party", "budget_cny", "diet", "interests",
    "rhythm", "must_visit", "start_date", "start_time", "opt_in",
    # 多城 / 住宿 / 餐饮（新增，全部可选）
    "destination", "max_cities", "lodging_area", "meal_pref",
)

#: 餐饮偏好的合法取值（决策 B：只问偏好，不问具体饭店）
#: 维护纪律（语义归一层 §④）：每加一个值，同时登记它的正反口语映射
#- 到 fsm._MEAL_HINTS——只加枚举不映射，用户答了照样再问一遍（实测死循环）。
MEAL_PREFS: tuple[str, ...] = (
    "local",        # 想吃本地菜
    "light",        # 清淡为主
    "spicy",        # 爱吃辣（「喜欢吃辣/无辣不欢」归一到这里）
    "kids_friendly",  # 适合带孩子
    "quick",        # 不想花时间排队
)

#: 住宿区域的合法取值（决策 A：只做区域级建议）
#: 用广西主要旅游片区，避免自由文本导致高德搜索无结果。
LODGING_AREAS: tuple[str, ...] = (
    "阳朔县", "桂林市区", "南宁市区", "北海市区", "兴坪镇", "遇龙河",
)

#: 住宿区域中心坐标（人工标注，用于把「住哪儿」变成行程起点）。
#:
#: 为什么需要：用户选「住在西街附近」时，最自然的期望是「从酒店出发」而不是
#: 「从某个景区出发」。区域级建议没有具体酒店，所以取该片区的**中心点**作为起点，
#: 并在名称里写清是区域中心（`origin.name` = 「西街周边（区域中心）」），
#: 不让用户误以为是精确的酒店位置。
#:
#: 坐标取该片区步行核心（WGS84，与 pois 同系）。宁可用粗略中心点，也不编具体酒店。
LODGING_AREA_CENTERS: dict[str, tuple[float, float, str]] = {
    "阳朔县": (24.7760, 110.4940, "阳朔县城"),
    "桂林市区": (25.2740, 110.2960, "桂林市中心"),
    "南宁市区": (22.8170, 108.3660, "南宁市中心"),
    "北海市区": (21.4730, 109.1190, "北海市中心"),
    "兴坪镇": (24.9265, 110.5305, "兴坪镇中心"),
    "遇龙河": (24.7950, 110.4460, "遇龙河沿岸"),
}


def lodging_area_origin(area: str) -> tuple[str, float, float] | None:
    """住宿区域 → (显示名, lat, lng)。未知区域返回 None（不猜坐标）。"""
    hit = LODGING_AREA_CENTERS.get((area or "").strip())
    if hit is None:
        return None
    lat, lng, label = hit
    return f"{label}（住宿区域中心）", lat, lng

#: 可选城市（代码, 中文名）。与 `web/src/data/scenic/*.json` 的 14 城一致，
#: 也与 `pois.city` 的存储口径一致。代码用于 i18n key（ask.city.opt.<code>）。
CITY_CHOICES: tuple[tuple[str, str], ...] = (
    ("guilin", "桂林市"), ("nanning", "南宁市"), ("liuzhou", "柳州市"),
    ("beihai", "北海市"), ("hechi", "河池市"), ("baise", "百色市"),
    ("guigang", "贵港市"), ("chongzuo", "崇左市"), ("wuzhou", "梧州市"),
    ("yulin", "玉林市"), ("qinzhou", "钦州市"), ("hezhou", "贺州市"),
    ("laibin", "来宾市"), ("fangchenggang", "防城港市"),
)

#: 城市中心坐标（lat, lng, 显示名）。用户用文字回答「从桂林出发」时，
#: 用它把城市名解析成可求解的出发地坐标。
#:
#: 为什么需要：出发地原先靠候选卡（列全库 200 条 POI）让用户点选，
#: 用户反馈"这么多景点让用户选择"——列表本身就是负担。改成直接问之后，
#: 用户说「桂林」，这里给出该市的地理中心作为出发点。
#:
#: 口径：坐标取市政府/市中心位置（WGS84，与 pois 同系）。**名称里明确标注
#: 「市中心」**，不伪装成精确地址；用户若要精确到某站点，可另行说明。
CITY_CENTERS: dict[str, tuple[float, float, str]] = {
    "桂林市": (25.2740, 110.2960, "桂林市中心"),
    "南宁市": (22.8170, 108.3660, "南宁市中心"),
    "柳州市": (24.3146, 109.4283, "柳州市中心"),
    "北海市": (21.4730, 109.1190, "北海市中心"),
    "河池市": (24.6929, 108.0854, "河池市中心"),
    "百色市": (23.9022, 106.6162, "百色市中心"),
    "贵港市": (23.1115, 109.5983, "贵港市中心"),
    "崇左市": (22.3770, 107.3650, "崇左市中心"),
    "梧州市": (23.4767, 111.2791, "梧州市中心"),
    "玉林市": (22.6540, 110.1810, "玉林市中心"),
    "钦州市": (21.9797, 108.6543, "钦州市中心"),
    "贺州市": (24.4035, 111.5672, "贺州市中心"),
    "来宾市": (23.7521, 109.2212, "来宾市中心"),
    "防城港市": (21.6869, 108.3547, "防城港市中心"),
}


def city_origin(text: str) -> tuple[str, float, float, str] | None:
    """从用户文字里解析出发城市 → (城市名, lat, lng, 显示名)。

    支持「桂林」「桂林市」「从桂林出发」等说法；返回 None 表示没识别到城市
    （调用方应继续追问，**不猜**）。

    重要边界：如果城市名后面紧跟**站点/具体地点**（「桂林北站」「桂林两江机场」
    「桂林漓江景区」），说明用户指的是那个具体地点而不是城市本身，
    这里返回 None，让调用方回退到 POI 精确匹配——否则「从桂林北站出发」
    会被当成「桂林市中心」，把用户明确说出的站点丢掉。
    """
    raw = (text or "").strip()
    if not raw:
        return None

    # 站点/具体地点后缀：出现这些就不按"城市中心"处理。
    # 判据用「包含」而不是「开头」——「桂林两江机场」的"机场"在末尾，
    # 用 startswith 会漏判，把机场当成市中心。
    specific_suffixes = (
        "站", "机场", "客运站", "码头", "港口", "港",
        "景区", "公园", "古镇", "广场", "酒店", "宾馆", "民宿",
        "机场", "动车站", "火车站", "汽车站",
    )

    def _has_specific_after(pos: int, city: str) -> bool:
        tail = raw[pos + len(city):]
        return any(suf in tail for suf in specific_suffixes)

    # 先精确匹配城市全名，再退到前两字（「桂林」→ 桂林市）
    for cn, (lat, lng, label) in CITY_CENTERS.items():
        pos = raw.find(cn)
        if pos >= 0 and not _has_specific_after(pos, cn):
            return cn, lat, lng, label
    for cn, (lat, lng, label) in CITY_CENTERS.items():
        short = cn[:2]
        if not short:
            continue
        pos = raw.find(short)
        if pos >= 0 and not _has_specific_after(pos, short):
            return cn, lat, lng, label
    return None

#: 显式天数表达（不包含裸数字：避免「我们 2 个人」被当成「2 天」）
_DAYS_PATTERNS = (
    r"[一两二三四五六七八九十\d]+\s*(?:天|日)\s*(?:一晚|两晚|\d晚)?(?!\s*[后後])",
    r"(?:one|two|three|four|five|six|seven|\d+)\s*(?:day|days|night|nights)\b",
    r"(?:một|hai|ba|bốn|năm|sáu|bảy|\d+)\s*ngày",
    r"\d+\s*วัน",
)
_DAYS_RE = re.compile("|".join(_DAYS_PATTERNS), re.IGNORECASE)

#: 同行人构成的显式表达（含「独自一人」——默认值也是 1 人，必须靠语义区分）
_PARTY_PATTERNS = (
    r"一个人|独自|单人|自己一个|solo|alone|by myself|một mình|คนเดียว",
    r"[一两二三四五六七八九十\d]+\s*(?:个)?人",
    # 「2个大人」「3 位成人」「4名成人」——量词「个」此前漏了，导致「2个大人」不算已提供
    r"[一两二三四五六七八九十\d]+\s*(?:个|位|名)?\s*(?:成人|大人)",
    r"[一两二三四五六七八九十\d]+\s*(?:位|名)\s*(?:成人|大人)",
    r"带(?:着)?\s*(?:老人|父母|爸|妈|孩子|小孩|娃)",
    r"(?:elder|senior|child|kid|couple|family)",
    r"(?:người già|trẻ em|gia đình|hai người)",
    r"(?:ผู้สูงอายุ|เด็ก|ครอบครัว|สองคน)",
)
_PARTY_RE = re.compile("|".join(_PARTY_PATTERNS), re.IGNORECASE)

_ORIGIN_RE = re.compile(r"从\s*(.{2,16}?)\s*(?:出发|走|启程|开始)|depart(?:ing)?\s+from\s+(.{2,24})", re.IGNORECASE)

#: 用户是否明确提到了出发时间。用于判断 start_time 算不算"已确认"——
#: 只有真的说了时间才跳过追问，否则一律问一次（问一次、可跳过）。
#: 覆盖：9点 / 09:00 / 8点半 / 9am / 9:30 / lúc 8 giờ / 8 นาฬิกา
_TIME_PATTERNS = (
    r"\d{1,2}\s*[:：]\s*\d{2}",
    r"\d{1,2}\s*[点點时時](?:\s*半|\s*\d{1,2}\s*分?)?",
    # 中文数字时刻：「九点」「十点半」「下午三点」。
    # 缺这一条时「每天早上九点出发」不算「已提供 start_time」，
    # 系统会再问一遍「几点出发」——典型的「它听不懂我说话」。
    r"[一二两三四五六七八九十]{1,3}\s*[点點时時](?:\s*半|\s*\d{1,2}\s*分?)?",
    r"\d{1,2}\s*(?:am|pm)\b",
    r"\d{1,2}\s*giờ",
    r"\d{1,2}\s*นาฬิกา",
)
_TIME_RE = re.compile("|".join(_TIME_PATTERNS), re.IGNORECASE)


def mentions_time(text: str) -> bool:
    """用户文本里是否明确提到了出发时间。

    用于判断 start_time 算不算「已确认」：LLM 常把 slots 里已有的默认值
    （09:00）当成用户说过，从而把它报进 `provided`，导致追问永不触发。
    以文本为准是唯一可靠的判据。
    """
    return bool(_TIME_RE.search(text or ""))


# ---------------- 具体字段信号（clarify 的「刹车」） ----------------
#
# 用途：行程对象决策判出 clarify（对象不明）时，**只要用户已经说了任何具体字段**，
# 就不许用固定澄清文案挡住他——放行给下游抽取，让 LLM / 规则去理解。
# 实测反例：「带老人去阳朔两天，预算三百」被回「请先告诉我先去哪个」，
# 用户的理解是「它听不懂人话」。

#: 预算表达（「预算三百」「人均 500」「花了多少钱」）
_BUDGET_PATTERNS = (
    r"预算|人均|费用|花费|开销|省钱|不要太贵|别太贵|不贵",
    r"\d+\s*(?:元|块|块钱|圆)",
    r"(?:¥|￥)\s*\d+",
    r"\d+\s*(?:rmb|cny|yuan)\b",
    r"ngân sách|giá|tiết kiệm",
    r"งบประมาณ|ราคา",
)
_BUDGET_RE = re.compile("|".join(_BUDGET_PATTERNS), re.IGNORECASE)

#: 住宿信号
_LODGING_SIGNAL = re.compile(r"住|酒店|宾馆|民宿|客栈|落脚|过夜|khách sạn|ที่พัก", re.IGNORECASE)

#: 用餐信号
_MEAL_SIGNAL = re.compile(r"吃|用餐|餐|美食|餐厅|小吃|夜宵|宵夜|早饭|午饭|晚饭|ăn|อาหาร", re.IGNORECASE)

#: 时段词（「早上」「下午」）。不参与 start_time 的「已确认」判定——
#: 那只认具体时刻；这里只用来判断「这句话像不像在说需求」。
_DAYTIME_SIGNAL = re.compile(
    r"早上|上午|中午|下午|傍晚|晚上|一早|一早起|sáng|chiều|tối|เช้า|บ่าย|เย็น",
    re.IGNORECASE,
)

#: 游玩偏好信号（不含交通工具与泛泛的「玩」）
_INTEREST_SIGNAL = re.compile(
    r"漂流|爬山|徒步|骑行|摄影|拍照|打卡|古镇|海滩|海岛|亲子|博物馆|演出|夜游|"
    r"日出|日落|温泉|梯田|溶洞|必去|景点|节奏|轻松|紧凑|老人|孩子|小孩|"
    r"điểm|chụp| trek| hiking",
    re.IGNORECASE,
)


def has_any_slot_signal(text: str) -> bool:
    """文本里是否已经带了**具体字段信号**（天数/人数/预算/时间/用餐/住宿/偏好）。

    只回答「有没有」——具体值仍由抽取层（LLM / 规则）去认。
    纯「想去某个地方」的句子不算（那种情况下对象决策才有意义）。
    """
    t = text or ""
    if not t.strip():
        return False
    return bool(
        _DAYS_RE.search(t)
        or _PARTY_RE.search(t)
        or _TIME_RE.search(t)
        or _DAYTIME_SIGNAL.search(t)
        or _BUDGET_RE.search(t)
        or _LODGING_SIGNAL.search(t)
        or _MEAL_SIGNAL.search(t)
        or _INTEREST_SIGNAL.search(t)
    )


#: 「同意 / 认可 / 就按这个」类应答（四语种）。用于「问一次可跳过」的附加追问：
#: 用户回「是的」「好的」「可以」，等同于同意采用当前（默认）值。
#:
#: 为什么必须有：`start_time` 是「问一次可跳过」的项，问句是「几点出发？」。
#: 用户回「是的」时规则抽取理解不了、LLM 也可能返回空，于是 missing 里仍然
#: 有 start_time → 同一个问题被再问一遍 → 死循环。这不是模型笨，是缺这条判据。
_AGREE_PATTERNS: tuple[str, ...] = (
    # 中文
    # 「没有」是附加追问最常见的否定回答（问用餐偏好答「没有」实测被当成
    # 「没听懂」再问一遍）——与「没有了/不用了」同属"不用补充"，一并接受。
    r"^(是|是的|对|对的|嗯|恩|好|好的|行|可以|成|没问题|就这样|就这样吧|按这个|按默认|"
    r"用默认|先用默认|默认|随便|都行|你定|听你的|不补充|没有了|没了|没有|没啥|暂无|不用了?|不需要|不加了?)$",
    # 英文
    r"^(yes|yeah|yep|ok|okay|sure|fine|correct|right|default|use default|"
    r"no|nope|nothing|none|that'?s? all|all good|go ahead|proceed)$",
    # 越南语
    r"^(vâng|đúng|đúng rồi|ừ|ừm|được|ok được|không|không có|mặc định|"
    r"dùng mặc định|thế là đủ|đủ rồi|không cần)$",
    # 泰语
    r"^(ใช่|ครับ|ค่ะ|โอเค|ได้|ไม่|ไม่เป็นไร|ค่าเริ่มต้น|ใช้ค่าเริ่มต้น|พอแล้ว|ไม่มี)$",
)
_AGREE_RE = re.compile("|".join(_AGREE_PATTERNS), re.IGNORECASE)


def is_agreement(text: str) -> bool:
    """这句话是不是单纯的「同意 / 不用补充」应答（没有携带任何槽位值）。

    只在**短句**上判定：长句里出现「好」不代表用户只是在同意
    （「好的那第二天改成遇龙河」是改需求，必须交给 LLM）。
    """
    t = re.sub(r"[\s，。！？、,.!?~～…]+", "", (text or "").strip())
    if not t or len(t) > 8:
        return False
    return bool(_AGREE_RE.match(t))


#: 「我还没定 / 你替我定」类应答（不是同意，但同样表示"别再问我这一项"）。
#: 与 is_agreement 分开：这里用**非锚定**匹配，因为用户常把它跟别的话连说，
#: 例如「还没定，你推荐」——锚定的同意正则匹配不到整句。
_DEFER_PATTERNS = (
    r"还没定|没定|还没想好|没想好|还没想|没想|不确定|不知道|不清楚",
    r"你推荐|你帮我推荐|你来定|你定|看你的|听你的|随你|随便|都行|无所谓|不挑",
)
_DEFER_RE = re.compile("|".join(_DEFER_PATTERNS), re.IGNORECASE)


def is_defer_answer(text: str) -> bool:
    """用户在追问下表示「这一项我拿不定主意，你定吧」。

    用途：把「还没定，你推荐」这类回答**留在当前追问**上——否则它会被
    IntentRouter 的推荐信号命中，整轮被带去景点推荐流，追问上下文直接丢失
    （实测：问「几点出发」答「还没定，你推荐」→ 弹出景点推荐卡 + 又问城市，
    且再答「按你推荐的来」仍重复推同一份，用户被卡死）。
    """
    t = (text or "").strip()
    if not t or len(t) > 20:
        return False
    return bool(_DEFER_RE.search(t))


# ---------------- 归一化 ----------------

def normalize_provided(raw: Iterable[Any] | None) -> set[str]:
    """把模型自报的 `provided` 收窄成合法槽位名集合（未知字段直接丢弃）。"""
    known = set(SLOT_FIELDS)
    out: set[str] = set()
    for item in raw or ():
        name = str(item).strip()
        if name in known:
            out.add(name)
    return out


def infer_confirmed(slots: SlotsIn, text: str, *, base: SlotsIn | None = None) -> set[str]:
    """模型未给出 `provided` 时的兼容判据：靠语义与值推断「哪些字段用户已明确」。

    只在模型输出没有 `provided` 字段时使用（老模型/规则兜底路径）。
    与旧实现的区别：不再用裸 `\\d` 判断天数，避免「2 个人」被当成「2 天」。
    """
    confirmed: set[str] = set()
    raw_text = text or ""

    if _DAYS_RE.search(raw_text):
        confirmed.add("days")
    elif slots.days != 1:
        confirmed.add("days")

    # origin 只按**实际有值**判定，绝不按"文本里出现了『从…出发』"判定。
    # 曾经的写法 `elif _ORIGIN_RE.search(raw_text): confirmed.add("origin")` 是真 bug：
    # 用户说「从桂林出发」时规则抽取可能因名称匹配不到而留空（`slots.origin is None`），
    # 但这句话仍被标记为"已提供 origin" → 不追问 → 一路走到求解才报
    # 「请先选择出发地」（实测：确认卡都出了，点生成才失败）。
    # 判据必须是「有值」而不是「提到过」。
    if slots.origin is not None:
        confirmed.add("origin")

    if _PARTY_RE.search(raw_text):
        confirmed.add("party")
    else:
        p = slots.party
        if p.adults > 1 or p.elders > 0 or p.children > 0:
            confirmed.add("party")

    if slots.start_date is not None and (base is None or slots.start_date != base.start_date):
        confirmed.add("start_date")
    # start_time 是「问一次可跳过」的附加项，只有在**用户文本真的提到时间**时才算已确认。
    # 不按「值等于 09:00 默认值」推断——那样每次都会把它算成已确认，追问永远不触发。
    if _TIME_RE.search(raw_text):
        confirmed.add("start_time")
    # 目的地：值非空即算已确认（用户说了城市名或点了城市）
    if slots.destination:
        confirmed.add("destination")
    if slots.lodging_area:
        confirmed.add("lodging_area")
    if slots.meal_pref:
        confirmed.add("meal_pref")
    if slots.budget_cny is not None and (base is None or slots.budget_cny != base.budget_cny):
        confirmed.add("budget_cny")
    if slots.diet:
        confirmed.add("diet")
    if slots.interests:
        confirmed.add("interests")
    if slots.must_visit:
        confirmed.add("must_visit")
    if slots.opt_in:
        confirmed.add("opt_in")
    return confirmed


# ---------------- 合并 ----------------

def merge_extraction(
    base: SlotsIn,
    extracted: SlotsIn,
    provided: set[str],
    *,
    locale: str,
) -> SlotsIn:
    """把「本轮新识别到的字段」合并进会话已有槽位（增量，不整体覆盖）。

    - 只采纳 `provided` 里的字段；未提供的字段一律保留 base 的值。
    - 列表型字段（diet / interests / must_visit / opt_in）取并集，不做替换：
      用户先说不吃辣、后说想吃本地菜，两条约束都要保留。
    - origin 仅在本次确实识别到（非空）时覆盖，避免空值把已确认出发地抹掉。
    """
    data = base.model_dump()
    new = extracted.model_dump()

    for field in ("days", "rhythm", "start_time", "locale"):
        if field in provided and new.get(field) not in (None, ""):
            data[field] = new[field]

    if "origin" in provided and new.get("origin"):
        data["origin"] = new["origin"]

    if "party" in provided and new.get("party"):
        data["party"] = new["party"]

    for field in ("budget_cny", "start_date"):
        if field in provided:
            data[field] = new.get(field)

    for field in ("diet", "interests", "must_visit", "opt_in"):
        if field in provided:
            merged = list(dict.fromkeys(list(data.get(field) or []) + list(new.get(field) or [])))
            data[field] = merged

    # 多城字段：destination 取并集；max_cities 跟随目标城市数。
    # 这是从首页推荐入口答城市、或直接说城市名时的主要写入路径——
    # 早期漏了这段，规则抽取虽然填了 destination，merge 后却被丢掉，
    # 形成「confirmed 里有 destination，值却是空列表」的矛盾状态。
    for field in ("destination", "meal_pref"):
        if field in provided and new.get(field):
            merged = list(dict.fromkeys(
                list(data.get(field) or []) + list(new.get(field) or [])
            ))
            data[field] = merged[:3] if field == "destination" else merged
    if data.get("destination"):
        data["max_cities"] = max(1, min(3, len(data["destination"])))
    if "lodging_area" in provided and new.get("lodging_area"):
        data["lodging_area"] = new["lodging_area"]

    if "strength" in provided and new.get("strength"):
        data["strength"] = new["strength"]
    if "budget_per_day_cny" in provided:
        data["budget_per_day_cny"] = new.get("budget_per_day_cny")

    data["locale"] = data.get("locale") or locale
    return SlotsIn(**data)


# ---------------- 完整性判定 ----------------

def missing_slots(
    slots: SlotsIn,
    confirmed: Iterable[str],
    *,
    anon: bool = False,
    assumed: Iterable[str] = (),
    include_extra: bool = True,
) -> list[str]:
    """返回仍缺失、需要向用户确认的槽位（按 ASK_ORDER 排序，附加项排在其后）。

    两段式：
    1. `REQUIRED`（origin / days / party）——缺失**阻塞求解**，缺什么问什么；
       - origin 无默认，必须点选/明说；
       - days / party 缺失就追问（匿名会话 days 由产品固定为 2，视为已确认）；
       - 用户显式选择「用默认值」的字段记入 assumed，不再追问（但会在界面标注）。
    2. `ASKABLE_EXTRA`（start_time）——**不阻塞求解**，但问一次让用户有机会改。
       用户点「先用默认」即记入 assumed 继续；不回答也能出报告，只是按默认值并标注。

    `include_extra=False` 用于「求解前的最后一道闸门」：那里只关心是否还有
    阻塞项，不该因为 start_time 没问过就把已经齐备的请求打回追问。
    """
    done = set(confirmed) | set(assumed)
    out: list[str] = []

    for name in ASK_ORDER:
        if name in done:
            continue
        if name == "days":
            if not anon:
                out.append(name)
            continue
        if name == "origin":
            if slots.origin is None:
                out.append(name)
            continue
        if name == "party":
            out.append(name)

    if include_extra and not out:
        # 只在硬必填全齐之后才追加附加项，避免一次抛多个问题给用户。
        # 每一项有自己的"是否已提供"判据：不是简单地看 confirmed，
        # 因为空列表（destination=[]）本身就是「用户没指定」，不能当成已提供。
        #
        # 但**已进 `done`（confirmed ∪ assumed）的必须跳过**：用户在附加项上说
        # 「先用默认 / 是的」时，`apply_assumption` 会把 destination/lodging_area/
        # meal_pref 置为「不限定」（空列表 / None），值仍然是空的。若不先看 done，
        # 这些项会被永远判成「缺失」→ 与下一个附加项交替反复追问（实测死循环）。
        for name in ASKABLE_EXTRA:
            if name in done:
                continue
            if name == "destination" and slots.destination:
                continue
            if name == "lodging_area" and slots.lodging_area:
                continue
            if name == "meal_pref" and slots.meal_pref:
                continue
            out.append(name)
            # 一轮只问一个：附加项之间不并列抛给用户
            break
    return out


def assumed_slots(slots: SlotsIn, confirmed: Iterable[str], *, assumed: Iterable[str] = ()) -> list[str]:
    """返回「本次结果用到了默认值」的槽位名，用于界面标注「按默认假设生成」。

    口径与设计文档 §5.4 默认值表一致：`DEFAULTABLE` 里用户没确认、
    且当前值等于默认值的字段，都要标注。
    """
    done = set(confirmed) | set(assumed)
    out: list[str] = []
    for name in DEFAULTABLE:
        if name in done:
            continue
        if name == "start_date":
            out.append(name)          # 缺失即取今天
        elif name == "start_time":
            if slots.start_time == "09:00":
                out.append(name)
        elif name == "budget_cny":
            if slots.budget_cny is None:
                out.append(name)
        elif name == "rhythm":
            if slots.rhythm == "relaxed":
                out.append(name)
    return out


def blocking_slots(missing: Iterable[str]) -> list[str]:
    """从 missing 里挑出「不确认就不能出报告」的硬必填项。"""
    return [m for m in missing if m in REQUIRED]


def apply_assumption(slots: SlotsIn, slot: str, *, today_iso: str) -> SlotsIn:
    """用户显式同意用默认值时，把默认值写进槽位（origin 不允许走这里）。"""
    if slot not in ASSUMABLE:
        raise ValueError(f"slot {slot} 不支持默认值")
    data = slots.model_dump()
    if slot == "start_date":
        data["start_date"] = today_iso
    elif slot == "budget_cny":
        data["budget_cny"] = None
    else:
        data[slot] = DEFAULTS[slot]
    return SlotsIn(**data)
